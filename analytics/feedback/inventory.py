#!/usr/bin/env python3
"""
Content inventory — the LEFT edge of the feedback loop.

Collects every content asset we've shipped into one normalized list, so the
outcome adapters (GA4, GSC, Twitter, HubSpot, Profound) can attribute
performance to each asset and the benchmark engine can grade it by age.

Sources (all direct HTTP, cron-safe):
  - Ghost blog posts       (Admin API, JWT)
  - Typefully Allium X      (published drafts -> tweet_id via x_published_url)
  - [later] LinkedIn, research-report gates

Normalized asset schema:
  {
    "asset_id":     "blog:<slug>" | "x:<tweet_id>",
    "type":         "blog" | "x" | "linkedin" | "report",
    "channel":      "Blog" | "X" | "LinkedIn",
    "title":        str,
    "url":          str,
    "published_at": ISO8601 str,
    "age_days":     int,
    "meta":         { ... source-specific ids ... }
  }
"""

import re
import json
import time
import hmac
import base64
import hashlib
import urllib.request
import urllib.error
from datetime import datetime, timezone

import config


def _now():
    return datetime.now(timezone.utc)


def _age_days(published_at: str) -> int | None:
    if not published_at:
        return None
    try:
        dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        return (_now() - dt).days
    except Exception:
        return None


def _http_get(url: str, headers: dict) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


# ── Ghost blog ────────────────────────────────────────────────────────────────

def _ghost_jwt(key_id: str, secret: str) -> str:
    def b64url(data):
        if isinstance(data, str):
            data = data.encode()
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    now = int(time.time())
    h = b64url(json.dumps({"alg": "HS256", "typ": "JWT", "kid": key_id}))
    p = b64url(json.dumps({"iat": now, "exp": now + 300, "aud": "/ghost/api/admin/"}))
    s = f"{h}.{p}"
    sig = b64url(hmac.new(bytes.fromhex(secret), s.encode(), hashlib.sha256).digest())
    return f"{s}.{sig}"


def ghost_assets() -> list[dict]:
    g = config.ghost_creds()
    if not (g["key_id"] and g["secret"]):
        return []
    assets, page = [], 1
    while True:
        url = (f"{g['base']}/ghost/api/admin/posts/"
               f"?limit=50&fields=id,title,url,slug,published_at,status"
               f"&filter=status:published&order=published_at%20desc&page={page}")
        token = _ghost_jwt(g["key_id"], g["secret"])
        data = _http_get(url, {"Authorization": f"Ghost {token}"})
        for p in data.get("posts", []):
            assets.append({
                "asset_id":     f"blog:{p.get('slug') or p.get('id')}",
                "type":         "blog",
                "channel":      "Blog",
                "title":        p.get("title", ""),
                "url":          p.get("url", ""),
                "published_at": p.get("published_at", ""),
                "age_days":     _age_days(p.get("published_at", "")),
                "meta":         {"ghost_id": p.get("id"), "slug": p.get("slug")},
            })
        if not data.get("meta", {}).get("pagination", {}).get("next"):
            break
        page += 1
    return assets


# ── Typefully / X ─────────────────────────────────────────────────────────────

_TWEET_ID_RE = re.compile(r"/status/(\d+)")
_LI_SHARE_RE = re.compile(r"urn:li:share:(\d+)")


def _typefully_get(path: str) -> dict:
    key = config.typefully_key()
    return _http_get(f"https://api.typefully.com{path}",
                     {"Authorization": f"Bearer {key}"})


def typefully_assets(since_date: str | None = None) -> list[dict]:
    """Published Allium posts from Typefully. Each draft can produce BOTH an X
    asset (tweet_id for engagement lookup) and a LinkedIn asset when cross-posted."""
    if not config.typefully_key():
        return []
    assets = []
    url = f"/v2/social-sets/{config.TYPEFULLY_ALLIUM_X_SET}/drafts?status=published&limit=50"
    while url:
        data = _typefully_get(url)
        for post in data.get("results", []):
            pub = (post.get("published_at") or "")
            if since_date and pub[:10] and pub[:10] < since_date:
                return assets
            text = (post.get("preview") or post.get("draft_title") or "").strip()
            title = (text[:100] + "…") if len(text) > 100 else text
            tf_id = post.get("id")

            x_url = post.get("x_published_url") or ""
            m = _TWEET_ID_RE.search(x_url)
            if m:
                assets.append({
                    "asset_id":     f"x:{m.group(1)}",
                    "type":         "x",
                    "channel":      "X",
                    "title":        title,
                    "url":          x_url,
                    "published_at": pub,
                    "age_days":     _age_days(pub),
                    "meta":         {"tweet_id": m.group(1), "typefully_id": tf_id},
                })

            li_url = post.get("linkedin_published_url") or ""
            lm = _LI_SHARE_RE.search(li_url)
            if lm:
                assets.append({
                    "asset_id":     f"li:{lm.group(1)}",
                    "type":         "linkedin",
                    "channel":      "LinkedIn",
                    "title":        title,
                    "url":          li_url,
                    "published_at": (post.get("linkedin_post_published_at") or pub),
                    "age_days":     _age_days(post.get("linkedin_post_published_at") or pub),
                    "meta":         {"li_share_id": lm.group(1), "typefully_id": tf_id},
                })
        nxt = data.get("next")
        url = nxt.replace("https://api.typefully.com", "") if nxt else None
    return assets


# ── Aggregate ─────────────────────────────────────────────────────────────────

def collect(since_date: str | None = None) -> list[dict]:
    assets = []
    try:
        assets += ghost_assets()
    except Exception as e:
        print(f"  ! ghost inventory failed: {e}")
    try:
        assets += typefully_assets(since_date=since_date)
    except Exception as e:
        print(f"  ! typefully inventory failed: {e}")
    return assets


if __name__ == "__main__":
    assets = collect()
    by_type = {}
    for a in assets:
        by_type[a["type"]] = by_type.get(a["type"], 0) + 1
    print(f"Collected {len(assets)} assets: {by_type}\n")
    for a in sorted(assets, key=lambda x: x["published_at"], reverse=True)[:8]:
        age = a["age_days"]
        print(f"  [{a['type']:>4}] {a['published_at'][:10]} ({age}d)  {a['title'][:60]}")
