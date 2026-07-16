# /// script
# dependencies = ["google-auth", "requests"]
# ///
"""
Outcome adapter: Google Search Console.  Run with uv:
    uv run outcomes_gsc.py

First-party search performance for the dashboard's Search panel AND the content
engine's learning signal (per-page clicks/impressions/position over time — better
than the Ahrefs position guess). Also surfaces REAL striking-distance queries:
non-brand terms we rank #5-20 for, the highest-ROI content targets.

Auth via the ga4-reader service account (added as a GSC user). Saves a "gsc" snapshot.
"""

import json
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone, timedelta
from calendar import monthrange

from google.oauth2 import service_account
import google.auth.transport.requests as gt

import config
import snapshots

SITE = "sc-domain:allium.so"
_URL = (f"https://searchconsole.googleapis.com/webmasters/v3/sites/"
        f"{urllib.parse.quote(SITE, safe='')}/searchAnalytics/query")


def _token():
    creds = service_account.Credentials.from_service_account_file(
        config.GA4_SA_KEY, scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    creds.refresh(gt.Request())
    return creds.token


def _q(token, dims, row_limit=25, start=None, end=None):
    body = {"startDate": start, "endDate": end, "dimensions": dims, "rowLimit": row_limit}
    req = urllib.request.Request(_URL, data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.load(r).get("rows", [])


def _row(r):
    return {"key": r["keys"][0], "clicks": r["clicks"], "impressions": r["impressions"],
            "ctr": round(r["ctr"] * 100, 1), "position": round(r["position"], 1)}


def run(save=True):
    token = _token()
    today = datetime.now(timezone.utc).date()
    end = (today - timedelta(days=3)).isoformat()      # GSC lags ~2-3 days
    start = (today - timedelta(days=31)).isoformat()

    tot = _q(token, [], 1, start, end)
    totals = ({"clicks": tot[0]["clicks"], "impressions": tot[0]["impressions"],
               "ctr": round(tot[0]["ctr"] * 100, 1), "position": round(tot[0]["position"], 1)} if tot else {})
    top_queries = [_row(r) for r in _q(token, ["query"], 25, start, end)]
    top_pages = [_row(r) for r in _q(token, ["page"], 20, start, end)]
    # per-page performance (for content decay: which posts have search traction)
    page_perf = {r["keys"][0]: {"clicks": r["clicks"], "impressions": r["impressions"],
                                "position": round(r["position"], 1)} for r in _q(token, ["page"], 250, start, end)}

    # striking distance: NON-brand queries we rank #5-20 for with real impressions
    # (pull deep — this is also the real keyword-footprint count, so don't cap it low)
    allq = [_row(r) for r in _q(token, ["query"], 25000, start, end)]
    striking = sorted(
        [q for q in allq if 5 <= q["position"] <= 20 and q["impressions"] >= 30 and "allium" not in q["key"].lower()],
        key=lambda q: q["impressions"], reverse=True)[:20]

    all_queries = {q["key"].lower(): {"position": q["position"], "impressions": q["impressions"],
                                      "clicks": q["clicks"]} for q in allq}

    # SEO progress: organic clicks + impressions by month (~6 months)
    tstart = (today - timedelta(days=182)).isoformat()
    month = {}
    for r in _q(token, ["date"], 500, tstart, end):
        mk = r["keys"][0][:7]
        m = month.setdefault(mk, {"clicks": 0, "impressions": 0})
        m["clicks"] += r["clicks"]
        m["impressions"] += r["impressions"]
    search_trend = [{"k": k, "clicks": round(month[k]["clicks"]), "impressions": round(month[k]["impressions"])}
                    for k in sorted(month)]

    # FOOTPRINT trend: distinct queries ranking page-1 (top-10) per calendar month.
    # Backfilled directly from GSC (one query-dim pull per month) so the trend is
    # populated on day one rather than waiting for daily snapshots to accumulate.
    footprint_trend = []
    y, mth = int(tstart[:4]), int(tstart[5:7])
    endy, endm = int(end[:4]), int(end[5:7])
    while (y, mth) <= (endy, endm):
        last = monthrange(y, mth)[1]
        full_me = f"{y:04d}-{mth:02d}-{last:02d}"
        ms = f"{y:04d}-{mth:02d}-01"
        me = min(full_me, end)
        rows = _q(token, ["query"], 25000, ms, me)
        page1 = sum(1 for r in rows if r["position"] <= 10)
        # partial = month not fully elapsed (or GSC's 2-3d lag clips it); a partial
        # month undercounts distinct keywords, so the dashboard omits it from the line.
        footprint_trend.append({"k": f"{y:04d}-{mth:02d}", "page1": page1,
                                "total": len(rows), "partial": me < full_me})
        mth += 1
        if mth > 12:
            mth, y = 1, y + 1

    # FOOTPRINT DECAY: non-brand keywords that were top-10 in a trailing baseline
    # window (~90d back) but have since fallen off page 1 — the refresh backlog.
    # Attributed to the page that ranked them. Auto-rolls as the windows advance.
    _BRAND = ("allium", "alium", "alliu", "aliom", "alloum", "alliun", "alluim")

    def _query_pages(s, e):
        d = {}
        for r in _q(token, ["query", "page"], 25000, s, e):
            q, pg = r["keys"][0], r["keys"][1]
            if q not in d or r["position"] < d[q]["pos"]:
                d[q] = {"pos": r["position"], "impr": r["impressions"], "page": pg}
        return d

    base_start = (today - timedelta(days=121)).isoformat()
    base_end = (today - timedelta(days=93)).isoformat()
    base_qp, now_qp = _query_pages(base_start, base_end), _query_pages(start, end)
    slipped = []
    for q, a in base_qp.items():
        if a["pos"] <= 10 and not any(t in q.lower() for t in _BRAND):
            n = now_qp.get(q)
            npos = n["pos"] if n else None
            if npos is None or npos > 10:
                slipped.append({"query": q, "base": round(a["pos"], 1),
                                "now": (round(npos, 1) if npos else None),
                                "impressions": a["impr"], "page": a["page"]})
    slipped.sort(key=lambda x: x["impressions"], reverse=True)
    _bypage = {}
    for s in slipped:
        b = _bypage.setdefault(s["page"], {"lost": 0, "impr": 0, "kw": []})
        b["lost"] += 1
        b["impr"] += s["impressions"]
        b["kw"].append({"query": s["query"], "base": s["base"], "now": s["now"], "impressions": s["impressions"]})
    # per-page keywords kept (slipped is impr-sorted) so the refresh engine can read
    # them straight from the snapshot without needing live GSC access.
    decay_pages = [{"page": p, "lost": v["lost"], "impressions": v["impr"], "keywords": v["kw"][:20]}
                   for p, v in sorted(_bypage.items(), key=lambda x: x[1]["lost"], reverse=True)[:10]]
    footprint_decay = {"base_range": [base_start, base_end], "now_range": [start, end],
                       "total_slipped": len(slipped), "pages": decay_pages, "keywords": slipped[:15]}

    out = {"totals": totals, "top_queries": top_queries, "top_pages": top_pages, "page_perf": page_perf,
           "striking_distance": striking, "all_queries": all_queries, "search_trend": search_trend,
           "footprint_trend": footprint_trend, "footprint_decay": footprint_decay,
           "range": [start, end],
           "pulled_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if save:
        snapshots.save("gsc", out)
    return out


if __name__ == "__main__":
    d = run()
    t = d["totals"]
    print(f"GSC snapshot saved (range {d['range'][0]}..{d['range'][1]}).")
    print(f"Totals: {t.get('clicks')} clicks / {t.get('impressions')} impressions / pos {t.get('position')}")
    print(f"\nStriking-distance NON-BRAND queries (#5-20, real content targets):")
    for q in d["striking_distance"][:12]:
        print(f"  pos {q['position']:>4}  impr {q['impressions']:>5}  clk {q['clicks']:>3}  {q['key'][:44]}")
