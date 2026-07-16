#!/usr/bin/env python3
"""
Outcome adapter: research-gate conversions (stage 3).  [UNBLOCKED — HubSpot]

The conversion stage of the funnel. For each research report gate form
(named "RES -- <Topic> -- Gate -- YYYY-MM"), pulls every submission with its
timestamp, so we get:
  - per-report submission totals (top-performing reports)
  - real weekly + monthly time-series (historical, backfilled from timestamps —
    not just forward-accumulated)

Conversion RATE (submissions / report-page views) needs GA4 for the denominator;
that fills in once the GA4 grant lands. Submissions themselves are fully live.
"""

import json
import re
import urllib.request
import urllib.error
from datetime import datetime, timezone

import config

BASE = "https://api.hubapi.com"
_NAME_RE = re.compile(r"RES\s*--\s*(.+?)\s*--\s*Gate", re.I)


def _get(url: str) -> dict:
    tok = config.hubspot_token()
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def _gate_forms() -> list[dict]:
    forms = _get(f"{BASE}/marketing/v3/forms?limit=100").get("results", [])
    out = []
    for f in forms:
        m = _NAME_RE.search(f.get("name") or "")
        if m:
            out.append({"id": f["id"], "name": f["name"], "report": m.group(1).strip()})
    return out


def _submission_dates(form_id: str) -> list[str]:
    """All submission dates (YYYY-MM-DD) for a form, following pagination."""
    dates, url = [], f"{BASE}/form-integrations/v1/submissions/forms/{form_id}?limit=50"
    while url:
        try:
            d = _get(url)
        except urllib.error.HTTPError as e:
            print(f"  ! submissions {form_id} {e.code}")
            break
        for s in d.get("results", []):
            ts = s.get("submittedAt")
            if ts:
                dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
                dates.append(dt.date().isoformat())
        after = (d.get("paging") or {}).get("next", {}).get("after")
        url = (f"{BASE}/form-integrations/v1/submissions/forms/{form_id}"
               f"?limit=50&after={after}") if after else None
    return dates


def _bucket(dates: list[str]) -> tuple[dict, dict]:
    """Return (by_month {YYYY-MM: n}, by_week {YYYY-Www: n})."""
    by_month, by_week = {}, {}
    for d in dates:
        dt = datetime.fromisoformat(d)
        mk = d[:7]
        iso = dt.isocalendar()
        wk = f"{iso[0]}-W{iso[1]:02d}"
        by_month[mk] = by_month.get(mk, 0) + 1
        by_week[wk] = by_week.get(wk, 0) + 1
    return by_month, by_week


def run() -> dict:
    forms = _gate_forms()
    reports, all_dates = [], []
    for f in forms:
        dates = _submission_dates(f["id"])
        all_dates += dates
        bm, bw = _bucket(dates)
        reports.append({
            "report": f["report"], "form_id": f["id"],
            "submissions": len(dates), "by_month": bm, "by_week": bw,
        })
    reports.sort(key=lambda r: r["submissions"], reverse=True)
    total_month, total_week = _bucket(all_dates)
    return {
        "total_submissions": len(all_dates),
        "reports": reports,
        "by_month": total_month,
        "by_week": total_week,
    }


if __name__ == "__main__":
    c = run()
    print(f"Research-gate conversions: {c['total_submissions']} total submissions across {len(c['reports'])} reports\n")
    print("Top reports by submissions:")
    for r in c["reports"][:10]:
        print(f"  {r['submissions']:>5}  {r['report']}")
    print("\nBy month:")
    for m in sorted(c["by_month"]):
        print(f"  {m}: {c['by_month'][m]}")