# /// script
# dependencies = ["google-auth", "requests"]
# ///
"""
Outcome adapter: GA4 traffic.  Run with uv (needs google-auth):
    uv run outcomes_ga4.py

Powers the dashboard's TRAFFIC stage, the conversion-RATE denominator (report-page
views), and a content-learning signal (pageviews per blog URL). Auth via the
ga4-reader service account. Saves a "ga4" snapshot that build_state.py reads.
"""

import json
import urllib.request
import urllib.error
from datetime import datetime, timezone

from google.oauth2 import service_account
import google.auth.transport.requests as gt

import config
import snapshots

_BASE = f"https://analyticsdata.googleapis.com/v1beta/properties/{config.GA4_PROPERTY_ID}:runReport"


def _token():
    creds = service_account.Credentials.from_service_account_file(
        config.GA4_SA_KEY, scopes=["https://www.googleapis.com/auth/analytics.readonly"])
    creds.refresh(gt.Request())
    return creds.token


def _rpt(token, body):
    req = urllib.request.Request(_BASE, data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.load(r)


def _totals(token, start):
    d = _rpt(token, {"dateRanges": [{"startDate": start, "endDate": "today"}],
                     "metrics": [{"name": "sessions"}, {"name": "totalUsers"}, {"name": "screenPageViews"}]})
    v = d["rows"][0]["metricValues"] if d.get("rows") else [{"value": 0}] * 3
    return {"sessions": int(v[0]["value"]), "users": int(v[1]["value"]), "pageviews": int(v[2]["value"])}


def run(save=True):
    token = _token()
    traffic = {w: _totals(token, s) for w, s in [("7d", "7daysAgo"), ("28d", "28daysAgo"), ("90d", "90daysAgo")]}

    # top pages by sessions (28d), with new users = acquisition
    tp = _rpt(token, {"dateRanges": [{"startDate": "28daysAgo", "endDate": "today"}],
                      "dimensions": [{"name": "pagePath"}, {"name": "pageTitle"}],
                      "metrics": [{"name": "sessions"}, {"name": "newUsers"}],
                      "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}], "limit": 30})
    top_pages = [{"path": r["dimensionValues"][0]["value"], "title": r["dimensionValues"][1]["value"],
                  "sessions": int(r["metricValues"][0]["value"]), "new_users": int(r["metricValues"][1]["value"])}
                 for r in tp.get("rows", [])]

    # report-page views (90d) -> conversion-rate denominator, keyed by path
    rp = _rpt(token, {"dateRanges": [{"startDate": "90daysAgo", "endDate": "today"}],
                      "dimensions": [{"name": "pagePath"}], "metrics": [{"name": "screenPageViews"}],
                      "dimensionFilter": {"filter": {"fieldName": "pagePath",
                                                     "stringFilter": {"matchType": "BEGINS_WITH", "value": "/reports/"}}},
                      "limit": 100})
    report_views = {r["dimensionValues"][0]["value"]: int(r["metricValues"][0]["value"]) for r in rp.get("rows", [])}

    # daily sessions (90d) for the weekly/monthly trend
    dl = _rpt(token, {"dateRanges": [{"startDate": "90daysAgo", "endDate": "today"}],
                      "dimensions": [{"name": "date"}], "metrics": [{"name": "sessions"}],
                      "orderBys": [{"dimension": {"dimensionName": "date"}}], "limit": 100})
    def _fd(v):
        return f"{v[:4]}-{v[4:6]}-{v[6:]}"
    daily = {_fd(r["dimensionValues"][0]["value"]): int(r["metricValues"][0]["value"]) for r in dl.get("rows", [])}

    # gate visits over time = report-page views by day (funnel middle stage)
    rd = _rpt(token, {"dateRanges": [{"startDate": "90daysAgo", "endDate": "today"}],
                      "dimensions": [{"name": "date"}], "metrics": [{"name": "screenPageViews"}],
                      "dimensionFilter": {"filter": {"fieldName": "pagePath",
                                                     "stringFilter": {"matchType": "BEGINS_WITH", "value": "/reports/"}}},
                      "orderBys": [{"dimension": {"dimensionName": "date"}}], "limit": 100})
    report_daily = {_fd(r["dimensionValues"][0]["value"]): int(r["metricValues"][0]["value"]) for r in rd.get("rows", [])}

    # blog pages (28d) for top-blog + per-post pageviews (content decay input)
    bp = _rpt(token, {"dateRanges": [{"startDate": "28daysAgo", "endDate": "today"}],
                      "dimensions": [{"name": "pagePath"}, {"name": "pageTitle"}],
                      "metrics": [{"name": "screenPageViews"}, {"name": "sessions"}, {"name": "newUsers"}],
                      "dimensionFilter": {"filter": {"fieldName": "pagePath",
                                                     "stringFilter": {"matchType": "BEGINS_WITH", "value": "/blog/"}}},
                      "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}], "limit": 80})
    blog_pages = [{"path": r["dimensionValues"][0]["value"], "title": r["dimensionValues"][1]["value"],
                   "pageviews": int(r["metricValues"][0]["value"]), "sessions": int(r["metricValues"][1]["value"]),
                   "new_users": int(r["metricValues"][2]["value"])} for r in bp.get("rows", [])]

    out = {"traffic": traffic, "top_pages": top_pages, "report_views": report_views, "daily": daily,
           "report_daily": report_daily, "blog_pages": blog_pages,
           "pulled_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if save:
        snapshots.save("ga4", out)
    return out


if __name__ == "__main__":
    d = run()
    t = d["traffic"]
    print(f"GA4 snapshot saved. 28d: {t['28d']['sessions']} sessions, {t['28d']['users']} users, {t['28d']['pageviews']} pageviews")
    print(f"Top pages: {len(d['top_pages'])} | report pages tracked: {len(d['report_views'])} | daily points: {len(d['daily'])}")
    print("Top 5 by sessions:")
    for p in d["top_pages"][:5]:
        print(f"  {p['sessions']:>6}  {p['path'][:52]}")
