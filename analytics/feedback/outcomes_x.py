#!/usr/bin/env python3
"""
Outcome adapter: X / Twitter engagement.  [UNBLOCKED — uses in-repo bearer]

Pulls current public_metrics for every X asset's tweet_id (batched 100/call) and
records a dated snapshot. Engagement = likes + retweets + replies + quotes
(same definition as automation/rodolf.py, for continuity).

Note: app-only bearer exposes public_metrics (likes/rt/reply/quote) but NOT
impression_count (that needs OAuth user context). Impressions can be layered in
later via the Typefully analytics endpoint if needed.
"""

import json
import urllib.request
import urllib.error

import config
import snapshots
import inventory


def _fetch_metrics(tweet_ids: list[str]) -> dict:
    bearer = config.twitter_bearer()
    if not bearer:
        return {}
    out = {}
    for i in range(0, len(tweet_ids), 100):
        batch = tweet_ids[i:i + 100]
        url = ("https://api.twitter.com/2/tweets"
               f"?ids={','.join(batch)}&tweet.fields=public_metrics")
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            print(f"  ! twitter {e.code}: {e.read().decode()[:200]}")
            continue
        for t in data.get("data", []):
            m = t.get("public_metrics", {})
            like = m.get("like_count", 0)
            rt   = m.get("retweet_count", 0)
            rep  = m.get("reply_count", 0)
            qt   = m.get("quote_count", 0)
            out[f"x:{t['id']}"] = {
                "likes": like, "retweets": rt, "replies": rep, "quotes": qt,
                "engagement": like + rt + rep + qt,
                "impressions": m.get("impression_count", 0),
            }
    return out


def run(assets: list[dict] | None = None, save_snapshot: bool = True) -> dict:
    assets = assets if assets is not None else inventory.collect()
    tweet_ids = [a["meta"]["tweet_id"] for a in assets
                 if a["type"] == "x" and a.get("meta", {}).get("tweet_id")]
    if not tweet_ids:
        return {}
    metrics = _fetch_metrics(tweet_ids)
    if save_snapshot and metrics:
        path = snapshots.save("x", metrics)
        print(f"  x snapshot: {len(metrics)} tweets -> {path}")
    return metrics


if __name__ == "__main__":
    m = run()
    ranked = sorted(m.items(), key=lambda kv: kv[1]["engagement"], reverse=True)
    print(f"\nTop X posts by engagement (of {len(m)}):")
    for aid, mm in ranked[:8]:
        print(f"  {mm['engagement']:>5}  ❤{mm['likes']} 🔁{mm['retweets']} 💬{mm['replies']} 🔖{mm['quotes']}  {aid}")
