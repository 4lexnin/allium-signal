#!/usr/bin/env python3
"""
Ahrefs rank tracker — the learning signal, available NOW (before GSC).

Snapshots allium.so's organic keyword positions (keyword -> best position + URL)
each run. Over time, benchmark.py reconstructs the position trajectory of each
published article: did it climb into page 1, and does it HOLD (proven) or slip
back (slop)? That verdict feeds the opportunity scorer + prompt library.

One Site Explorer call per run (~unit-cheap). GSC later adds clicks/impressions.
Run: python3 rank_tracker.py
"""

import json
import urllib.request
import urllib.error
import urllib.parse

import config
import snapshots


def fetch_ranks() -> dict:
    params = {"country": "us", "target": "allium.so", "mode": "subdomains", "protocol": "both",
              "select": "keyword,volume,keyword_difficulty,best_position,best_position_url",
              "order_by": "volume:desc", "limit": 500, "date": snapshots._today()}
    url = "https://api.ahrefs.com/v3/site-explorer/organic-keywords?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {config.ahrefs_key()}",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            rows = json.load(r).get("keywords", [])
    except urllib.error.HTTPError as e:
        print(f"  ! ahrefs {e.code}: {e.read().decode()[:150]}")
        return {}
    return {r["keyword"]: {"position": r.get("best_position"), "url": r.get("best_position_url"),
                           "volume": r.get("volume"), "kd": r.get("keyword_difficulty")}
            for r in rows if r.get("keyword")}


def run(save: bool = True) -> dict:
    ranks = fetch_ranks()
    if save and ranks:
        snapshots.save("ahrefs_ranks", ranks)
    return ranks


def trend() -> list[dict]:
    """Position change per keyword between the first and latest snapshot."""
    hist = snapshots.history("ahrefs_ranks")
    if len(hist) < 2:
        return []
    first, last = hist[0]["metrics"], hist[-1]["metrics"]
    out = []
    for kw, cur in last.items():
        old = first.get(kw)
        if old and cur.get("position") and old.get("position"):
            out.append({"keyword": kw, "from": old["position"], "to": cur["position"],
                        "delta": old["position"] - cur["position"], "url": cur.get("url"),
                        "volume": cur.get("volume")})
    out.sort(key=lambda r: r["delta"], reverse=True)
    return out


if __name__ == "__main__":
    ranks = run()
    print(f"Snapshotted {len(ranks)} ranking keywords for allium.so.")
    hist = snapshots.history("ahrefs_ranks")
    print(f"Rank snapshots on file: {len(hist)}"
          + ("" if len(hist) >= 2 else "  (need >=2 for movement; collecting forward)"))
    for t in trend()[:10]:
        arrow = "up" if t["delta"] > 0 else "down" if t["delta"] < 0 else "flat"
        print(f"  {t['keyword'][:36]:<37} {t['from']:>3} -> {t['to']:>3} ({arrow} {abs(t['delta'])})")
