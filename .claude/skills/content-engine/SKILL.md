---
name: content-engine
description: >
  Generate data-grounded, SEO/GEO-optimized educational articles for the Allium
  blog and publish them as Ghost drafts for review. Use when asked to "write an
  article on X", "run the content engine", "generate SEO content", "draft a blog
  post on <topic>", or to work through the keyword opportunity backlog. Backlog-driven,
  draft-for-review, no social push. Learns from Ahrefs rank tracking.
---

# Content Engine

Turns a winnable keyword into a publishable, on-brand, data-grounded article as a
Ghost **draft for review**. This is the SEO/GEO surface-area play (rank on Google +
get cited by AI answer engines), not a social push. All scripts live in
`analytics/feedback/`. Run with `python3` from that directory.

## The pipeline (per article)

1. **Pick a topic** from the ranked backlog (or take an explicit keyword).
2. **Ground** on real Allium data (data mode) or run topical mode (no proprietary data).
3. **Internal links** pulled from the existing Ghost inventory.
4. **Draft** (Claude): quotable definition, key takeaways, why-it-matters-now, how-it-works,
   comparison table, concrete before/after benefits, risks, FAQ. Bloomberg-explainer tone, Allium voice.
5. **QA / fact-check gate** (Claude): every stat verified against the data; copy rules
   (no em dash / AI-tells / meta-pointers / customer claims) enforced.
6. **House cover** (citation-to-blog A/B style).
7. **Create Ghost draft** with meta, tags, FAQ + JSON-LD schema, feature image.
8. **Human reviews** in Ghost, edits, publishes. (This is the gate — no auto-publish yet.)

## Commands

```bash
cd analytics/feedback

# 1. Refresh the opportunity backlog (weekly). Ranked winnable keywords across themes.
python3 opportunities_ahrefs.py

# 2. Generate an article -> Ghost draft for review
python3 generate_article.py "what is tokenization" --data rwa   # data-backed (moat)
python3 generate_article.py "how do stablecoins work"           # topical educational
python3 generate_article.py "<keyword>" --dry                   # preview, no draft
#   --base A|B   alternate cover background   --data <theme>   grounding theme

# 3. Snapshot rankings (the learning signal) — run on a schedule
python3 rank_tracker.py

# 4. REFRESH a decayed post (recovery mode) -> updates the LIVE post in place
python3 generate_article.py --refresh "<live post url>"        # e.g. a /blog/... URL
python3 generate_article.py --refresh "<url>" --dry            # preview, writes nothing
#   Reads the page's slipped page-1 keywords from the GSC snapshot (the
#   "Fell off page 1" panel on the dashboard's Content Ops tab), updates the
#   year + comparison tables + lost-intent sections, keeps what works, then
#   UPDATES THE LIVE POST at the same URL/slug (equity-preserving). The QA pass
#   is the review gate; a timestamped backup of the old content is saved to
#   cache/refresh_backups/ first, and Ghost keeps a revision, so it's revertible.
```

## Refresh vs generate

- **generate** (`"<keyword>"`) = net-new post for a keyword we don't own yet (breadth).
  Creates a Ghost DRAFT for review (no auto-publish).
- **refresh** (`--refresh <url>`) = recover a post that has slipped off page 1 (depth).
  Updates the LIVE post IN PLACE (same URL) — best practice for recovery: preserves
  backlinks/history, avoids cannibalization + duplicate-content. The "Fell off page 1"
  dashboard panel is the backlog; work the top pages by keywords-lost.

## Grounding modes

- **data**: `--data rwa` queries Allium for real figures (the moat), features + fact-checks them.
  Add more themes by adding a grounder to `GROUNDERS` in `generate_article.py`
  (e.g. stablecoins, onchain volumes). Prefer data mode whenever a topic has an Allium data angle.
- **topical** (default): authoritative educational content, no invented statistics. Works for any keyword.

## Cadence & flow

- **Ramp, don't dump.** Start ~2-3 articles/week (matches existing muscle, keeps review sane,
  avoids looking like an AI content farm on a thin domain). Scale on evidence (see Learning).
- Weekly: refresh backlog → generate the next N unpublished winnable keywords → review + publish.
- The backlog auto-dedupes against published titles.

## Learning loop

- Every published post enters the content inventory (`inventory.py`).
- `rank_tracker.py` snapshots allium.so keyword positions over time (Ahrefs, available now).
- `benchmark.py` runs the decay test (7/14/28/60/90 days): does an article climb and HOLD (proven)
  or spike then slip (slop)?
- Verdict feeds back: up-weight themes/formats that rank, down-weight decayers, spawn variants of winners.
- GSC (pending access) will later add clicks/impressions on top of the Ahrefs position signal.

## Guardrails (built in)

- **Fact-check gate**: no stat ships unless it's in the query result (data mode) / no fabricated stats (topical).
- **Voice/copy rules**: no em dashes, no AI-tell phrasing, no unverified customer claims (never KPMG), not promotional.
- **Dedup**: backlog skips topics already published.
- **Draft-for-review**: nothing auto-publishes; a human is the final gate. No social push.

## Files

- `opportunities_ahrefs.py` — keyword backlog (Ahrefs)
- `allium_query.py` — Allium data grounding
- `generate_article.py` — the generator (draft + QA + cover + Ghost draft)
- `visuals.py` — house cover (citation-to-blog style); charts deferred
- `rank_tracker.py` — Ahrefs rank snapshots (learning signal)
- `benchmark.py` / `snapshots.py` — decay test + snapshot memory
- `config.py` — secret resolution (Allium, Anthropic, Ghost, Ahrefs, HubSpot)

## Not yet / graduation path

- Auto-publish for proven categories (after trust is built on draft-for-review).
- Selective social promotion of standout data-backed flagships (draft-behind tagging).
- More `--data` grounders; additional page templates (comparison, "best/top N" listicles).
