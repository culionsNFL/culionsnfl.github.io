#!/usr/bin/env python3
"""Build index.html for the CU Lions NFL Wins League site.

  python3 scripts/build.py [--offline path/to/games.csv]

Pipeline: fetch nflverse results -> compute standings (with invariant checks)
-> attach the hand-written blurbs and story -> inject into template.html ->
wrap as a standalone document -> write index.html.

compute.compute() raises SystemExit on any arithmetic inconsistency, so a bad
data feed fails the build instead of publishing wrong numbers.
"""
import argparse, csv, datetime, io, json, os, re, sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import compute  # noqa: E402

SEASON = int(os.environ.get("SEASON", "2026"))

HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><text y='14' font-size='14'>%F0%9F%8F%88</text></svg>">
<meta http-equiv="Cache-Control" content="no-cache">
"""
TAIL = "\n</body>\n</html>\n"

SITE = "https://culionsnfl.github.io"


def esc(s):
    """Escape for an HTML attribute."""
    return (s.replace("&", "&amp;").replace('"', "&quot;")
             .replace("<", "&lt;").replace(">", "&gt;"))


def share_tags(payload):
    """Link-preview tags. The image is fixed; the description is rebuilt every
    time, so a link pasted into a group chat carries the current standings."""
    pts = payload["points"]
    order = sorted(pts.items(), key=lambda kv: (-kv[1], kv[0]))

    def num(v):
        return str(int(v)) if float(v).is_integer() else ("%.1f" % v)

    lead_val = order[0][1]
    leaders = [o for o, v in order if v == lead_val]
    if len(leaders) == 1:
        head = "%s leads on %s" % (leaders[0], num(lead_val))
    else:
        head = "%s tied on %s" % (" and ".join(leaders), num(lead_val))

    wk = payload.get("currentWeek")
    if not wk:
        when = "Final"
    elif payload.get("curPlayed"):
        when = "Week %s, %s of %s played" % (wk, payload["curPlayed"], payload["curTotal"])
    else:
        when = "Week %s up next" % wk

    desc = "%s — %s. %s." % (when, head,
                             ", ".join("%s %s" % (o, num(v)) for o, v in order))
    title = "CU Lions NFL Wins League"
    return "\n".join([
        '<meta name="description" content="%s">' % esc(desc),
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="%s">' % esc(title),
        '<meta property="og:title" content="%s">' % esc(title),
        '<meta property="og:description" content="%s">' % esc(desc),
        '<meta property="og:url" content="%s/">' % SITE,
        '<meta property="og:image" content="%s/preview.png">' % SITE,
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        '<meta property="og:image:alt" content="%s">' % esc(title),
        '<meta name="twitter:card" content="summary_large_image">',
        '<meta name="twitter:title" content="%s">' % esc(title),
        '<meta name="twitter:description" content="%s">' % esc(desc),
        '<meta name="twitter:image" content="%s/preview.png">' % SITE,
    ])


def read_json(path, default, url=None):
    """The file in the repo, or — when content/sources.json names a URL for it
    — the hosted copy instead.

    The storylines are written by hand and change several times a week, while
    everything else on the page is derived from the feed. Fetching them from a
    hosted copy means a new story goes live on the next scheduled rebuild with
    no commit, so the only thing that has to be uploaded here is code.

    The repo copy is always the fallback: a hosted file that is unreachable,
    unshared, or serving something that is not JSON must never be able to blank
    the page. A fetched copy is written back to the repo path when it differs,
    so the fallback stays current and the last good content is in version
    control rather than only in somebody's Drive.
    """
    if url:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "culions-build"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8")
            data = json.loads(raw)          # not JSON -> straight to the fallback
            if not data:
                raise ValueError("empty")
            try:
                current = io.open(path, encoding="utf-8").read()
            except Exception:
                current = None
            if current != raw:
                with io.open(path, "w", encoding="utf-8") as fh:
                    fh.write(raw)
                print("%s: refreshed from %s" % (os.path.basename(path), url))
            return data
        except Exception as exc:                                  # noqa: BLE001
            print("%s: remote fetch failed (%s) - using the copy in the repo"
                  % (os.path.basename(path), exc))
    try:
        with io.open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", help="use a local games.csv instead of fetching")
    args = ap.parse_args()

    if args.offline:
        with io.open(args.offline, encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
    else:
        rows = compute.fetch()

    payload = compute.compute(rows, SEASON)
    # Optional: {"blurbs": "<url>", "story": "<url>"}. Absent or empty and the
    # build reads the repo copies exactly as it always has.
    src = read_json(os.path.join(ROOT, "content", "sources.json"), {})
    payload["blurbs"] = read_json(os.path.join(ROOT, "content", "blurbs.json"), {},
                                  src.get("blurbs"))
    story = read_json(os.path.join(ROOT, "content", "story.json"), None,
                      src.get("story"))
    if story:
        payload["story"] = story
    payload["refreshNote"] = ("Scores and standings rebuild automatically every morning; "
                              "storylines are written by hand")

    # Projected finish. Posted spreads where the books have priced a game,
    # season-strength Elo everywhere else. Never fail the build over it: a
    # page without the projection is better than no page.
    try:
        import project
        season_rows = [r for r in rows if str(r.get("season")) == str(SEASON)]
        proj = project.project(season_rows, payload, project.read_lines())
        if proj:
            payload["projection"] = proj
    except Exception as exc:                      # noqa: BLE001
        print("projection skipped: %s" % exc)

    with io.open(os.path.join(ROOT, "template.html"), encoding="utf-8") as fh:
        tpl = fh.read()

    block = ('<script id="payload" type="application/json">\n'
             + json.dumps(payload, indent=1, sort_keys=True)
             + '\n</script>')
    out, n = re.subn(r'<script id="payload" type="application/json">.*?</script>',
                     lambda _m: block, tpl, count=1, flags=re.S)
    if n != 1:
        raise SystemExit("FAIL: could not find the payload block in template.html")

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = (HEAD + share_tags(payload) + "\n<!-- built " + stamp + " -->\n"
           + "</head>\n<body>\n" + out + TAIL)

    with io.open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(doc)

    c = payload["checks"]
    print("built index.html — %d bytes | week %s, %s of %s played | %d wins / %d losses / %d ties / %d teams"
          % (len(doc), payload["currentWeek"], payload["curPlayed"], payload["curTotal"],
             c["wins"], c["losses"], c["ties"], c["teams"]))


if __name__ == "__main__":
    main()
