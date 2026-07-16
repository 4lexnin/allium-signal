#!/usr/bin/env python3
"""
Outcome adapter: HubSpot funnel.  [UNBLOCKED — token resolved by config]

Top-of-funnel "results" numbers for the exec dashboard (the outcomes Jay stresses
measuring from day one): new contacts and new MQLs over rolling windows, plus the
total contact base. Uses the CRM search API's `total` field (limit=1) so we count
without paging the whole object set.

Account-level metrics (not per-asset), so these land in state.funnel. We still
snapshot them daily under source "funnel" so the trend accumulates over time.
"""

import json
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

import config
import snapshots

BASE = "https://api.hubapi.com"
WINDOWS = (7, 30, 90)


def _ms_days_ago(n: int) -> int:
    return int((datetime.now(timezone.utc) - timedelta(days=n)).timestamp() * 1000)


def _search_total(obj: str, filters: list) -> int | None:
    token = config.hubspot_token()
    if not token:
        return None
    body = json.dumps({
        "filterGroups": [{"filters": filters}] if filters else [],
        "limit": 1,
    }).encode()
    req = urllib.request.Request(
        f"{BASE}/crm/v3/objects/{obj}/search",
        data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r).get("total")
    except urllib.error.HTTPError as e:
        print(f"  ! hubspot {e.code}: {e.read().decode()[:200]}")
        return None


# current lifecycle-stage distribution = the funnel snapshot. Recorded daily, so
# "new MQLs / opportunities" fall out of the day-over-day delta over time.
STAGES = ["lead", "marketingqualifiedlead", "salesqualifiedlead", "opportunity", "customer"]


def run(save_snapshot: bool = True) -> dict:
    out = {"total_contacts": _search_total("contacts", [])}
    for n in WINDOWS:
        out[f"new_contacts_{n}d"] = _search_total(
            "contacts", [{"propertyName": "createdate", "operator": "GTE", "value": _ms_days_ago(n)}])
    stages = {}
    for stage in STAGES:
        stages[stage] = _search_total(
            "contacts", [{"propertyName": "lifecyclestage", "operator": "EQ", "value": stage}])
    out["stages"] = stages
    if save_snapshot and out.get("total_contacts") is not None:
        snapshots.save("funnel", {"funnel": out})
    return out


if __name__ == "__main__":
    f = run(save_snapshot=False)
    print("HubSpot funnel:")
    print(f"  total contacts      : {f.get('total_contacts')}")
    print(f"  new contacts 7/30/90: {f.get('new_contacts_7d')} / {f.get('new_contacts_30d')} / {f.get('new_contacts_90d')}")
    print(f"  lifecycle stages    : {f.get('stages')}")
