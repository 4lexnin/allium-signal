#!/usr/bin/env python3
"""
Outcome adapter: X impressions + engagement (OAuth 1.0a, Pay Per Use).

Impressions live in organic_metrics, which requires user-context auth as the tweet
author (@AlliumLabs). Signs requests with OAuth 1.0a (stdlib HMAC-SHA1, cron-safe)
and pulls impression_count + engagement per tweet, saving an enriched "x" snapshot
that build_state reads for the Reach stage.

Needs credits on the Pay Per Use project (402 = balance empty). Run: python3 outcomes_x_impressions.py
"""

import os
import time
import hmac
import base64
import hashlib
import json
import urllib.parse
import urllib.request
import urllib.error

import config
import snapshots
import inventory


def _oauth_header(method, base_url, params):
    x = config.x_oauth()
    o = {"oauth_consumer_key": x["api_key"],
         "oauth_nonce": base64.b64encode(os.urandom(16)).decode().strip("="),
         "oauth_signature_method": "HMAC-SHA1", "oauth_timestamp": str(int(time.time())),
         "oauth_token": x["access_token"], "oauth_version": "1.0"}
    allp = {**params, **o}
    enc = lambda s: urllib.parse.quote(str(s), safe="")
    pstr = "&".join(f"{enc(k)}={enc(allp[k])}" for k in sorted(allp))
    base = "&".join([method, enc(base_url), enc(pstr)])
    key = f"{enc(x['api_secret'])}&{enc(x['access_secret'])}"
    o["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{enc(k)}="{enc(v)}"' for k, v in o.items())


def _fetch(tweet_ids):
    out = {}
    base = "https://api.twitter.com/2/tweets"
    for i in range(0, len(tweet_ids), 100):
        batch = tweet_ids[i:i + 100]
        params = {"ids": ",".join(batch), "tweet.fields": "organic_metrics,public_metrics"}
        url = base + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": _oauth_header("GET", base, params)})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=30))
        except urllib.error.HTTPError as e:
            print(f"  ! x {e.code}: {e.read().decode()[:160]}")
            continue
        for t in d.get("data", []):
            om = t.get("organic_metrics") or {}
            pm = t.get("public_metrics") or {}
            like = pm.get("like_count", 0); rt = pm.get("retweet_count", 0)
            rep = pm.get("reply_count", 0); qt = pm.get("quote_count", 0)
            out[f"x:{t['id']}"] = {
                "impressions": om.get("impression_count"),
                "likes": like, "retweets": rt, "replies": rep, "quotes": qt,
                "engagement": like + rt + rep + qt,
                "link_clicks": om.get("url_link_clicks"), "profile_clicks": om.get("user_profile_clicks"),
            }
    return out


def run(assets=None, save_snapshot=True):
    assets = assets if assets is not None else inventory.collect()
    ids = [a["meta"]["tweet_id"] for a in assets if a["type"] == "x" and a.get("meta", {}).get("tweet_id")]
    if not ids:
        return {}
    metrics = _fetch(ids)
    if save_snapshot and metrics:
        snapshots.save("x", metrics)   # enriched "x" snapshot (now includes impressions)
        print(f"  x snapshot: {len(metrics)} tweets (with impressions)")
    return metrics


if __name__ == "__main__":
    m = run()
    have = [v for v in m.values() if v.get("impressions") is not None]
    print(f"\nPulled {len(m)} tweets, {len(have)} with impressions.")
    for aid, mm in sorted(m.items(), key=lambda kv: kv[1].get("impressions") or 0, reverse=True)[:8]:
        print(f"  impr {mm.get('impressions')}  eng {mm['engagement']}  {aid}")
