#!/usr/bin/env python3
"""Project the final standings for the CU Lions NFL Wins League.

Two inputs, in order of preference, per remaining game:

  1. A posted spread from content/lines.json. Books price the current week
     and nothing beyond it, so this covers one week at a time.
  2. An Elo rating built from this season's actual results, for every week
     the books have not priced yet.

Both become a home-team win probability, and the rest of the season is then
simulated many times to get each owner's chance of finishing first, second
or third. Ties for a place split the credit evenly, so each place is worth
exactly one owner rather than inflating everybody.

Note: this reads the raw schedule rows, not payload["games"], which carries
only the current and previous week.
"""
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

SIMS = 40000
HOME_EDGE = 55.0      # Elo points, a bit over two on the scoreboard
K = 20.0
SEED = 20261215       # fixed, so the same data always renders the same page


def _done(row):
    return row.get("away_score") not in (None, "")


def elo_ratings(rows):
    """Standard Elo with a margin-of-victory multiplier, over played games."""
    r = {}
    for row in sorted(rows, key=lambda x: (int(x["week"]), str(x.get("gameday")))):
        if not _done(row):
            continue
        a, h = row["away_team"], row["home_team"]
        asc, hsc = int(row["away_score"]), int(row["home_score"])
        r.setdefault(a, 1500.0)
        r.setdefault(h, 1500.0)
        diff = (r[h] + HOME_EDGE) - r[a]
        exp_h = 1.0 / (1.0 + 10 ** (-diff / 400.0))
        margin = abs(hsc - asc)
        if hsc == asc:
            score_h, margin = 0.5, 1
        else:
            score_h = 1.0 if hsc > asc else 0.0
        # A blowout by an already-strong team should move the rating less.
        signed = diff if score_h >= 0.5 else -diff
        mult = (2.2 / (0.001 * signed + 2.2)) * (margin + 1) ** 0.8 / 1.8
        delta = K * mult * (score_h - exp_h)
        r[h] += delta
        r[a] -= delta
    return r


def win_prob(row, r, lines):
    """Home win probability for one unplayed game."""
    key = "%s:%s@%s" % (row["week"], row["away_team"], row["home_team"])
    if key in lines:
        # Spread to win probability: the standard NFL logistic fit, under
        # which a three-point home favourite wins a shade over 60%.
        spread = float(lines[key])          # positive = home favoured
        return 1.0 / (1.0 + 10 ** (-spread / 15.6))
    ra = r.get(row["away_team"], 1500.0)
    rh = r.get(row["home_team"], 1500.0) + HOME_EDGE
    return 1.0 / (1.0 + 10 ** (-(rh - ra) / 400.0))


def feed_lines(rows):
    """Spreads carried in the nflverse feed itself (spread_line, positive =
    home favoured) — the same convention content/lines.json uses. Saves
    hand-entering a slate every week; lines.json still wins where it has an
    entry, so a stale or corrected number can be overridden by hand."""
    out = {}
    for row in rows:
        raw = str(row.get("spread_line", "")).strip()
        if raw in ("", "nan", "None"):
            continue
        try:
            out["%s:%s@%s" % (row["week"], row["away_team"], row["home_team"])] = float(raw)
        except ValueError:
            continue
    return out


def project(rows, payload, lines):
    todo = [x for x in rows if not _done(x)]
    if not todo:
        return None

    merged = feed_lines(rows)
    merged.update(lines or {})
    lines = merged

    owner_of = {}
    for o, teams in payload["rosters"].items():
        for t in teams:
            owner_of[t] = o
    owners = sorted(payload["rosters"])
    base = {o: payload["points"][o] for o in owners}

    r = elo_ratings(rows)
    probs = []
    priced = 0
    for row in todo:
        a, h = owner_of.get(row["away_team"]), owner_of.get(row["home_team"])
        if a is None or h is None:
            continue
        key = "%s:%s@%s" % (row["week"], row["away_team"], row["home_team"])
        if key in lines:
            priced += 1
        probs.append((a, h, win_prob(row, r, lines)))

    rng = random.Random(SEED)
    place = {o: [0.0, 0.0, 0.0] for o in owners}
    total = {o: 0.0 for o in owners}

    for _ in range(SIMS):
        pts = dict(base)
        for ao, ho, p in probs:
            if rng.random() < p:
                pts[ho] += 1
            else:
                pts[ao] += 1
        for o in owners:
            total[o] += pts[o]
        order = sorted(owners, key=lambda o: -pts[o])
        i = 0
        while i < len(order) and i < 3:
            j = i
            while j + 1 < len(order) and pts[order[j + 1]] == pts[order[i]]:
                j += 1
            group, n = order[i:j + 1], j - i + 1
            # The group occupies places i..j; each member takes an equal
            # share of every one of those places that is in the top three.
            for slot in range(i, min(j + 1, 3)):
                for o in group:
                    place[o][slot] += 1.0 / n
            i = j + 1

    out = {}
    for o in owners:
        out[o] = {
            "p1": round(100.0 * place[o][0] / SIMS, 1),
            "p2": round(100.0 * place[o][1] / SIMS, 1),
            "p3": round(100.0 * place[o][2] / SIMS, 1),
            "proj": round(total[o] / SIMS, 1),
        }
    return {
        "owners": out,
        "games": len(probs),
        "priced": priced,
        "sims": SIMS,
    }


def read_lines():
    path = os.path.join(ROOT, "content", "lines.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


if __name__ == "__main__":
    import sys
    sys.path.insert(0, HERE)
    import compute
    season = int(os.environ.get("SEASON", "2026"))
    rows = [x for x in compute.fetch() if str(x.get("season")) == str(season)]
    payload = compute.compute(rows, season)
    res = project(rows, payload, read_lines())
    for o, v in sorted(res["owners"].items(), key=lambda kv: -kv[1]["p1"]):
        print("%-9s proj %5.1f   1st %5.1f%%  2nd %5.1f%%  3rd %5.1f%%  top3 %5.1f%%"
              % (o, v["proj"], v["p1"], v["p2"], v["p3"], v["p1"] + v["p2"] + v["p3"]))
    print("%d games left, %d priced from posted lines, %d sims"
          % (res["games"], res["priced"], res["sims"]))
