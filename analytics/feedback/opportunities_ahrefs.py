#!/usr/bin/env python3
"""
Opportunity engine (data layer) — Ahrefs Keywords Explorer.

Expands seed themes into candidate keywords, then filters to WINNABLE + EDUCATIONAL
opportunities: informational intent (questions / "what is" / "how") + low-enough
difficulty + real volume, deduped against content we've already published.

Output = a ranked content backlog feeding the generation core (what to write next).

Unit-frugal: results cached per seed per day under cache/ahrefs/ so re-runs are free.
Ahrefs Lite = 100k units/mo; each seed pull is limited to keep spend small.
Run: python3 opportunities_ahrefs.py
"""

import json
import re
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone

import config
import inventory

SEEDS = {
    "Stablecoins & payments": ["stablecoin", "stablecoin payments"],
    "Onchain data & analytics": ["blockchain data", "onchain analytics"],
    "Tokenization & RWA": ["tokenization", "tokenized treasuries"],
    "Ecosystem deep-dives": ["hyperliquid", "onchain perps"],
}

PER_SEED = 40
MIN_VOLUME = 150
MAX_DIFFICULTY = 45
_EDU_RE = re.compile(r"\b(what|what's|how|why|when|which|who|is|are|does|do|vs|versus|"
                     r"best|top|guide|explained|meaning|definition|examples?)\b", re.I)
# temporal / news / price / brand-ticker noise — not evergreen SEO/GEO targets
_NEWS_RE = re.compile(r"\b(news|today|update|updates|latest|breaking|price|20\d\d|q[1-4])\b", re.I)

_CACHE = config.CACHE_DIR / "ahrefs"


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _matching_terms(seed: str) -> list[dict]:
    _CACHE.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", seed.lower())
    cache_file = _CACHE / f"{slug}_{_today()}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())
    params = {"country": "us", "keywords": seed, "select": "keyword,volume,difficulty",
              "limit": PER_SEED, "order_by": "volume:desc", "match_mode": "terms"}
    url = "https://api.ahrefs.com/v3/keywords-explorer/matching-terms?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {config.ahrefs_key()}",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            rows = json.load(r).get("keywords", [])
    except urllib.error.HTTPError as e:
        print(f"  ! ahrefs {seed}: {e.code} {e.read().decode()[:120]}")
        rows = []
    cache_file.write_text(json.dumps(rows))
    return rows


def _existing_topics() -> set:
    """Coarse dedup set from published blog titles (token bag)."""
    toks = set()
    try:
        for a in inventory.ghost_assets():
            for w in re.findall(r"[a-z0-9]+", a["title"].lower()):
                if len(w) > 3:
                    toks.add(w)
    except Exception:
        pass
    return toks


def scan() -> list[dict]:
    existing = _existing_topics()
    seen, out = set(), []
    for theme, seeds in SEEDS.items():
        for seed in seeds:
            for r in _matching_terms(seed):
                kw = (r.get("keyword") or "").strip().lower()
                vol = r.get("volume") or 0
                kd = r.get("difficulty") or 0
                if not kw or kw in seen:
                    continue
                seen.add(kw)
                if _NEWS_RE.search(kw):          # skip temporal/news/price/ticker terms
                    continue
                educational = bool(_EDU_RE.search(kw))
                max_kd = 60 if educational else MAX_DIFFICULTY   # educational worth a bit more difficulty (GEO)
                if vol < MIN_VOLUME or kd > max_kd:
                    continue
                # coarse dedup: skip if most content words already covered by a post
                words = [w for w in re.findall(r"[a-z0-9]+", kw) if len(w) > 3]
                covered = words and sum(w in existing for w in words) / len(words) > 0.75
                if covered:
                    continue
                score = round(vol / (kd + 10) * (1.3 if educational else 1.0))
                out.append({"theme": theme, "keyword": kw, "volume": vol,
                            "difficulty": kd, "educational": educational, "score": score})
    out.sort(key=lambda r: r["score"], reverse=True)
    return out


if __name__ == "__main__":
    backlog = scan()
    print(f"Winnable opportunities (vol>={MIN_VOLUME}, KD<={MAX_DIFFICULTY}): {len(backlog)}\n")
    print(f"{'KEYWORD':<40}{'VOL':>7}{'KD':>4}{'EDU':>5}{'SCORE':>7}  THEME")
    for r in backlog[:20]:
        print(f"{r['keyword'][:39]:<40}{r['volume']:>7}{r['difficulty']:>4}"
              f"{'yes' if r['educational'] else '-':>5}{r['score']:>7}  {r['theme']}")