#!/usr/bin/env python3
"""
Content decay — classify published blog posts as winners (graduate) vs losers (prune).

Joins Ghost inventory (age) + GA4 blog traffic + GSC search clicks/position + Ahrefs
positions, keyed by slug. Applies the decay logic:
  - WINNER (graduate): mature post pulling real traffic/search -> promote, internal-link, refresh.
  - LOSER (prune): old post with ~zero traffic and no ranking -> unpublish or rework.
  - TRACKING: too new or middling to judge yet.

This is a current-state heuristic; the true decay curve (does it climb and HOLD?)
sharpens as daily GA4/GSC/Ahrefs snapshots accumulate via benchmark.py.
"""


def _best_position(slug, gsc_pages, ahrefs_by_url):
    cand = []
    for url, pp in gsc_pages.items():
        if slug and slug in url and pp.get("position"):
            cand.append(pp["position"])
    for url, pos in ahrefs_by_url.items():
        if slug and slug in url and pos:
            cand.append(pos)
    return min(cand) if cand else None


def classify(assets, ga4, gsc, ahrefs):
    ga4_blog = {p["path"]: p for p in ga4.get("blog_pages", [])}
    gsc_pages = gsc.get("page_perf", {}) or {}
    ahrefs_by_url = {}
    for _, d in (ahrefs or {}).items():
        u, pos = d.get("url"), d.get("position")
        if u and pos and (u not in ahrefs_by_url or pos < ahrefs_by_url[u]):
            ahrefs_by_url[u] = pos

    winners, losers, tracking = [], [], 0
    for a in assets:
        if a["type"] != "blog":
            continue
        slug = (a.get("meta") or {}).get("slug")
        age = a.get("age_days") or 0
        sess = next((ga4_blog[p]["sessions"] for p in (f"/blog/{slug}/", f"/blog/{slug}") if p in ga4_blog), 0)
        gsc_hit = next((v for k, v in gsc_pages.items() if slug and slug in k), None)
        clicks = gsc_hit["clicks"] if gsc_hit else 0
        pos = _best_position(slug, gsc_pages, ahrefs_by_url)
        rec = {"title": a["title"], "url": a["url"], "age_days": age,
               "sessions": sess, "clicks": clicks, "position": pos}

        if age >= 28 and (sess >= 100 or clicks >= 20 or (pos and pos <= 10)):
            winners.append(rec)
        elif age >= 90 and sess < 10 and clicks < 2 and (not pos or pos > 30):
            losers.append(rec)
        else:
            tracking += 1

    winners.sort(key=lambda r: r["sessions"] + r["clicks"] * 5, reverse=True)
    losers.sort(key=lambda r: r["age_days"], reverse=True)
    return {"winners": winners, "losers": losers, "tracking": tracking,
            "note": "Current-state heuristic (age + traffic + search). Decay trajectory sharpens as snapshots accumulate."}
