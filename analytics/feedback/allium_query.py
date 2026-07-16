#!/usr/bin/env python3
"""
Minimal Allium Explorer async query helper (stdlib only) — data grounding for the
generation engine. Mirrors the pattern in automation/newsletter_generator.py but
without its matplotlib/etc dependencies so it's cron/uv-safe.
"""

import os
import json
import time
import urllib.request
import urllib.error

import config

BASE = "https://api.allium.so"
CREDS = os.path.expanduser("~/.allium/credentials")


def _req(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json", "X-API-KEY": config.allium_key()})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Allium {method} {path} -> {e.code}: {e.read().decode()[:300]}")


def _query_id():
    """Reuse the stored explorer template query, or create one."""
    if os.path.exists(CREDS):
        for line in open(CREDS):
            if line.strip().startswith("QUERY_ID="):
                return line.split("=", 1)[1].strip()
    qid = _req("POST", "/api/v1/explorer/queries",
               {"title": "Feedback gen template", "config": {"sql": "{{ sql_query }}", "limit": 10000}})["query_id"]
    with open(CREDS, "a") as f:
        f.write(f"\nQUERY_ID={qid}\n")
    return qid


def run_sql(sql: str, label: str = "query", max_polls: int = 60) -> list[dict]:
    qid = _query_id()
    run_id = _req("POST", f"/api/v1/explorer/queries/{qid}/run-async",
                  {"parameters": {"sql_query": sql}})["run_id"]
    for _ in range(max_polls):
        time.sleep(3)
        st = _req("GET", f"/api/v1/explorer/query-runs/{run_id}")
        status = st.get("status", "")
        if status == "success":
            res = _req("GET", f"/api/v1/explorer/query-runs/{run_id}/results")
            return res.get("data", []) if isinstance(res, dict) else res
        if status == "failed":
            raise RuntimeError(f"{label} failed: {st.get('error')}")
    raise RuntimeError(f"{label} timed out")


if __name__ == "__main__":
    sql = """
    SELECT asset_class, SUM(market_cap_usd) AS mcap
    FROM crosschain.rwa.metrics_daily
    WHERE date = (SELECT MAX(date) FROM crosschain.rwa.metrics_daily)
      AND market_cap_usd IS NOT NULL
    GROUP BY asset_class ORDER BY mcap DESC
    """
    rows = run_sql(sql, "rwa snapshot")
    total = sum(float(r["mcap"]) for r in rows if r.get("mcap"))
    print(f"Total tokenized RWA onchain: ${total/1e9:.1f}B\n")
    for r in rows:
        print(f"  {r['asset_class']:<14} ${float(r['mcap'])/1e9:>7.2f}B")
