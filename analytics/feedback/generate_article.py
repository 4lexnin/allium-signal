#!/usr/bin/env python3
"""
Generation core — data-grounded, SEO/GEO-optimized article generator (reusable).

  python3 generate_article.py "what is tokenization" --data rwa      # data-backed
  python3 generate_article.py "how do stablecoins work"              # topical
  python3 generate_article.py "..." --dry                            # no publish, print summary

Pipeline: ground -> internal links -> draft (Claude) -> QA/fact-check (Claude)
-> house cover -> create Ghost DRAFT (for review). SEO/GEO surface-area play; no
social push. Two grounding modes:
  - data  : queries Allium for real stats (the moat); features them, fact-checked.
  - topical: no proprietary data; authoritative educational content, no invented stats.
"""

import sys
import re
import json
import argparse
import urllib.request
import urllib.error
from datetime import date

import config
import inventory
import allium_query
import snapshots
import visuals

MODEL = "claude-opus-4-8"

VOICE = """Allium brand voice (follow strictly):
- Allium is "the data foundation for onchain finance" / "data plumbers". Production-grade infrastructure that ingests raw data from 150+ blockchains and standardizes it into verticals (stablecoins, RWAs, lending, staking), delivered via databases, APIs, and data streams.
- Allium is NOT a dashboard / analytics / explorer product. Never describe it as one.
- Proof points: use SPARINGLY and ONLY these publicly verifiable ones: the Federal Reserve cited Allium data in research; Allium powered Visa's stablecoin dashboard and a16z's State of Crypto report. Do NOT claim any company is a "customer" (never name KPMG or others). Do NOT drop a roster of company names. Any Allium mention must be factual and non-promotional.
- Do NOT say "best data" — say accountable / reliable / SOC-certified.
- No competitor bashing. No token price or market speculation.
COPY RULES (hard):
- NO em dashes anywhere. Use commas, periods, or parentheses.
- NEVER use "it's not X, it's Y" constructions or similar AI-coded phrasing.
- No META-POINTER sentences that refer to other parts of the page ("see the FAQ below", "as noted above").
- No fluff, no buzzwords, no "in today's fast-paced world" openers. Friendly, direct, show don't tell."""


def claude(prompt, max_tokens=9000):
    body = json.dumps({"model": MODEL, "max_tokens": max_tokens,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body,
                                 headers={"x-api-key": config.anthropic_key(), "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)["content"][0]["text"]


def parse_json(text):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()).strip()
    return json.loads(t[t.find("{"):t.rfind("}") + 1])


# ── grounding ─────────────────────────────────────────────────────────────────

def ground_rwa():
    snap = allium_query.run_sql("""
        SELECT asset_class, SUM(market_cap_usd) AS mcap,
               (SELECT MAX(date) FROM crosschain.rwa.metrics_daily) AS snapshot_date
        FROM crosschain.rwa.metrics_daily
        WHERE date = (SELECT MAX(date) FROM crosschain.rwa.metrics_daily) AND market_cap_usd IS NOT NULL
        GROUP BY asset_class ORDER BY mcap DESC""", "rwa snapshot")
    total = sum(float(r["mcap"]) for r in snap if r.get("mcap"))
    date = (snap[0].get("snapshot_date") or "")[:10] if snap else ""
    lab = {"rates": "tokenized Treasuries & money market funds", "commodities": "tokenized commodities like gold",
           "credit": "tokenized private credit & corporate debt", "private_funds": "tokenized private funds",
           "equities": "tokenized equities and stocks", "real_estate": "tokenized real estate", "fx": "tokenized FX"}
    lines = [f"- {lab.get(r['asset_class'], r['asset_class'])}: ${float(r['mcap'])/1e9:.1f}B" for r in snap if r.get("mcap")]
    growth = ""
    try:
        g = allium_query.run_sql("""
            SELECT date, SUM(market_cap_usd) AS mcap FROM crosschain.rwa.metrics_daily
            WHERE date = (SELECT MAX(date) FROM crosschain.rwa.metrics_daily)
               OR date = (SELECT MAX(date) FROM crosschain.rwa.metrics_daily
                          WHERE date <= DATEADD(year,-1,(SELECT MAX(date) FROM crosschain.rwa.metrics_daily)))
            GROUP BY date ORDER BY date""", "rwa growth")
        if len(g) == 2 and float(g[0]["mcap"]):
            pct = round((float(g[1]["mcap"]) - float(g[0]["mcap"])) / float(g[0]["mcap"]) * 100)
            growth = f"\nTrailing-year growth ~{pct}%, up from ${float(g[0]['mcap'])/1e9:.1f}B."
    except Exception:
        pass
    facts = (f"ALLIUM ONCHAIN RWA DATA (as of {date}). Source: Allium crosschain RWA dataset.\n"
             f"Total real-world assets tokenized onchain: ${total/1e9:.1f}B.\n" + "\n".join(lines) + growth +
             "\nThese are the ONLY hard figures you may cite. Do not invent per-issuer AUM or other stats.")
    return {"facts": facts}


GROUNDERS = {"rwa": ground_rwa}   # add stablecoins/etc. queries here over time


def ground(theme):
    if theme and theme in GROUNDERS:
        return GROUNDERS[theme]()
    return {"facts": None}   # topical mode


def internal_links():
    try:
        posts = inventory.ghost_assets()
    except Exception:
        return []
    pat = re.compile(r"token|rwa|real.world|treasur|onchain|stablecoin|institution|fund|equit|data|chain", re.I)
    return [{"title": p["title"], "url": p["url"]} for p in posts if pat.search(p["title"])][:8]


# ── draft + QA ────────────────────────────────────────────────────────────────

def draft(keyword, facts, links):
    link_txt = "\n".join(f"- {l['title']}: {l['url']}" for l in links) or "(none)"
    if facts:
        data_block = (f"UNIQUE DATA (our moat). Establish Allium as the authority EARLY: cite this dataset "
                      f"within the first 150 words, attributed like \"According to Allium's dataset, ...\", "
                      f"and reuse it where relevant.\n{facts}")
        data_rule = "Feature the Allium figures prominently and attribute them; use the real numbers in the 'what/how' sections."
    else:
        data_block = ("This is a TOPICAL educational piece. You have NO proprietary dataset for it. Do NOT invent "
                      "statistics or present specific numbers as precise data. Explain concepts clearly and accurately. "
                      "Mention Allium only if genuinely relevant to the topic, briefly and factually.")
        data_rule = "Do not fabricate statistics. Prefer clear explanation over numbers you cannot verify."
    prompt = f"""You are Allium's senior editor. Write a definitive educational explainer for the query below that ranks on Google AND gets cited by AI answer engines. Model the tone on a Bloomberg explainer: authoritative, concrete, every section answers "why should I care?".

TARGET KEYWORD: "{keyword}" (include natural variations)

{VOICE}

{data_block}
{data_rule}

INTERNAL LINKS (weave in 4-6 with natural anchor text):
{link_txt}

REQUIRED STRUCTURE:
1. Open with a crisp 2-3 sentence definition/answer an AI can quote verbatim (no preamble).
2. "Key takeaways" — 3-5 standalone citable bullets.
3. A "why this matters now" section grounded in real, current context (name real players/products qualitatively where relevant; do NOT attach specific dollar figures to individual companies unless in the approved data).
4. A clear step-by-step "how it works" section.
5. The substantive body sections the topic needs, each answering "why should I care?".
6. Where the topic supports it, a COMPARISON TABLE as HTML <table> (concrete cells).
7. CONCRETE benefits stated as real before/after (e.g. "Faster settlement: capital isn't locked up for two business days waiting to settle"). No one-word benefits.
8. "Risks and open questions" — honest, specific.
9. FAQ: 5-6 real Q&As in the "faq" JSON field ONLY. Do NOT put an FAQ section or heading in body_html.
Length: 1500-2100 words.

META DESCRIPTION: natural, compelling for click-through, ~155 chars, include the keyword. Do NOT shoehorn statistics.

Return ONLY valid JSON, no fences, keys EXACTLY:
{{"title":"SEO title with keyword, <=60 chars","meta_description":"natural, ~155 chars","excerpt":"1-2 sentences","cover_subtitle":"short descriptive phrase for the cover, <=70 chars","tags":["3-5 tags"],"body_html":"clean semantic HTML (<h2>,<h3>,<p>,<ul>,<li>,<a href>,<table>...); NO FAQ heading; no <html>/<body> wrapper; no inline styles","faq":[{{"q":"...","a":"..."}}]}}"""
    return parse_json(claude(prompt))


def qa(article, facts, max_tokens=9000):
    check = (f"Approved data facts (the ONLY figures allowed):\n{facts}\n1. FACT-CHECK: every dollar/percent figure "
             "must match the approved facts; remove/correct unsupported numbers; add no new stats."
             if facts else
             "1. NO-FABRICATION: this is a topical piece with no dataset. Remove any invented/specific statistic presented as precise data.")
    prompt = f"""Final QA pass on this article JSON:
{json.dumps(article)}

{check}
2. COPY RULES: remove ALL em dashes; remove "it's not X, it's Y" and AI-tell phrasing; cut fluff.
3. VOICE: Allium framed as data infrastructure, never a dashboard/analytics tool; never "best data"; no customer claims (never KPMG or a roster); trim any marketing-heavy Allium paragraph by ~30%.
4. META-POINTERS: delete "see below"/"answered below"/"as noted above" sentences. If meta_description shoehorns a statistic or reads awkwardly, rewrite it natural + compelling + keyword-forward.
5. STRUCTURE: strong quotable opening, "why it matters now", concrete before/after benefits, a populated "faq" field (5-6 Q&As), and body_html with NO FAQ heading. Fix anything weak.
6. Every section answers "why should I care?". Return ONLY valid JSON, no fences."""
    return parse_json(claude(prompt, max_tokens))


# ── publish (create draft) ────────────────────────────────────────────────────

def faq_html(a):
    return ("<h2>Frequently asked questions</h2>" +
            "".join(f"<h3>{f['q']}</h3><p>{f['a']}</p>" for f in a.get("faq", []))) if a.get("faq") else ""


def jsonld(a):
    blocks = [{"@context": "https://schema.org", "@type": "Article", "headline": a["title"],
               "description": a["meta_description"]}]
    if a.get("faq"):
        blocks.append({"@context": "https://schema.org", "@type": "FAQPage",
                       "mainEntity": [{"@type": "Question", "name": f["q"],
                                       "acceptedAnswer": {"@type": "Answer", "text": f["a"]}} for f in a["faq"]]})
    return "".join(f'<script type="application/ld+json">{json.dumps(b)}</script>' for b in blocks)


def create_draft(article, cover_url):
    g = config.ghost_creds()
    host = g["base"].replace("/blog", "")
    token = inventory._ghost_jwt(g["key_id"], g["secret"])
    html = re.sub(r"(?i)<h2[^>]*>[^<]*frequently asked questions[^<]*</h2>", "", article["body_html"])
    html = html.replace("{{RWA_CHART}}", "") + faq_html(article)
    payload = {"posts": [{
        "title": article["title"], "html": html, "status": "draft",
        "custom_excerpt": article.get("excerpt", "")[:300],
        "meta_title": article["title"], "meta_description": article["meta_description"],
        "feature_image": cover_url, "codeinjection_head": jsonld(article),
        "tags": [{"name": t} for t in article.get("tags", [])] + [{"name": "SEO"}],
    }]}
    req = urllib.request.Request(f"{g['base']}/ghost/api/admin/posts/?source=html",
                                 data=json.dumps(payload).encode(), method="POST",
                                 headers={"Authorization": f"Ghost {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            post = json.load(r)["posts"][0]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Ghost create {e.code}: {e.read().decode()[:300]}")
    return {"id": post["id"], "admin": f"{host}/ghost/#/editor/post/{post['id']}"}


def record_target(keyword, url):
    p = config.KEYWORD_TARGETS_PATH
    try:
        data = json.loads(p.read_text()) if p.exists() else []
    except Exception:
        data = []
    kl = keyword.lower()
    existing = next((t for t in data if (t.get("keyword") or "").lower() == kl), None)
    if existing:
        # pre-seeded target (e.g. status "planned") — flip it to a drafted article in place
        existing["url"] = url
        existing["status"] = "draft"
    else:
        data.append({"keyword": keyword, "url": url, "status": "draft"})
    p.write_text(json.dumps(data, indent=2))


# ── refresh mode (recover a decayed post) ──────────────────────────────────────

def _slug_from_url(url):
    return url.rstrip("/").split("/")[-1]


def fetch_ghost_post(slug):
    g = config.ghost_creds()
    token = inventory._ghost_jwt(g["key_id"], g["secret"])
    url = f"{g['base']}/ghost/api/admin/posts/slug/{slug}/?formats=html"
    req = urllib.request.Request(url, headers={"Authorization": f"Ghost {token}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            p = json.load(r)["posts"][0]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Ghost fetch {e.code} for slug '{slug}': {e.read().decode()[:200]}")
    return {"id": p["id"], "title": p["title"], "html": p.get("html") or "", "slug": p["slug"],
            "updated_at": p.get("updated_at"), "status": p.get("status"), "url": p.get("url")}


def _backup_post(post):
    """Save current title + html before an in-place update, so a refresh is revertible."""
    d = config.CACHE_DIR / "refresh_backups"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{post['slug']}-{date.today().isoformat()}.html"
    f.write_text(f"<!-- title: {post['title']} -->\n<!-- updated_at: {post['updated_at']} -->\n"
                 f"<!-- source: {post.get('url')} -->\n\n{post['html']}")
    return f


def update_post_inplace(post, article):
    """PUT the refreshed content onto the EXISTING post id — same URL/slug, stays
    published. Omits tags + feature_image so Ghost leaves them untouched. Ghost
    requires the current updated_at for collision detection and keeps a revision."""
    g = config.ghost_creds()
    host = g["base"].replace("/blog", "")
    token = inventory._ghost_jwt(g["key_id"], g["secret"])
    html = re.sub(r"(?i)<h2[^>]*>[^<]*frequently asked questions[^<]*</h2>", "", article["body_html"])
    html = html.replace("{{RWA_CHART}}", "") + faq_html(article)
    payload = {"posts": [{
        "updated_at": post["updated_at"],
        "title": article["title"], "html": html,
        "custom_excerpt": article.get("excerpt", "")[:300],
        "meta_title": article["title"], "meta_description": article["meta_description"],
        "codeinjection_head": jsonld(article),
    }]}
    req = urllib.request.Request(f"{g['base']}/ghost/api/admin/posts/{post['id']}/?source=html",
                                 data=json.dumps(payload).encode(), method="PUT",
                                 headers={"Authorization": f"Ghost {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            p = json.load(r)["posts"][0]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Ghost update {e.code}: {e.read().decode()[:300]}")
    return {"id": p["id"], "url": p.get("url"), "status": p.get("status"),
            "admin": f"{host}/ghost/#/editor/post/{p['id']}"}


def slipped_keywords_for(url):
    """The page's lost page-1 keywords, read straight from the latest GSC snapshot."""
    snap = snapshots.latest("gsc") or {}
    pages = ((snap.get("metrics") or {}).get("footprint_decay") or {}).get("pages", [])
    slug = _slug_from_url(url)
    for p in pages:
        if _slug_from_url(p["page"]) == slug or slug in p["page"]:
            return p.get("keywords", [])
    return []


def draft_refresh(post, keywords, facts):
    yr = date.today().year
    kw_txt = "\n".join(
        f"- {k['query']} (was #{k['base']:.0f}, now {'#'+format(k['now'],'.0f') if k.get('now') else 'off page 1'})"
        for k in keywords[:20]) or "(none captured — refresh for freshness + depth)"
    data_block = (f"UNIQUE DATA (our moat), weave in and attribute to Allium:\n{facts}" if facts
                  else "Topical refresh: do NOT invent statistics; keep only verifiable facts.")
    data_rule = ("Feature the Allium figures and attribute them." if facts
                 else "Do not fabricate statistics.")
    prompt = f"""You are Allium's senior editor. REFRESH an existing blog post that has DECAYED in Google rankings. Goal: reclaim the page-1 positions it lost, by updating and deepening it (not rewriting from scratch).

EXISTING TITLE: {post['title']}
EXISTING POST HTML:
{post['html'][:12000]}

This post has SLIPPED off page 1 for these real queries. Rework the content to win them back — cover each intent directly, expand the matching sections, and rebuild any comparison as a concrete HTML <table>:
{kw_txt}

{VOICE}

{data_block}
{data_rule}

REFRESH RULES (hard):
- Preserve what works: keep the strong structure, correct facts, and good sections. Improve, don't discard.
- Update anything stale: bump year references to {yr}; refresh "as of"/dated framing and any outdated claims.
- Rebuild or expand the comparison table(s) with concrete, current cells.
- Strengthen the sections that map to the lost queries above so the intent is answered head-on.
- Keep the FAQ in the "faq" field only (no FAQ heading in body_html). Length 1600-2300 words.

META DESCRIPTION: natural, compelling, ~155 chars, keyword-forward, current.

Return ONLY valid JSON, no fences, keys EXACTLY:
{{"title":"SEO title, <=60 chars","meta_description":"~155 chars","excerpt":"1-2 sentences","cover_subtitle":"<=70 chars","tags":["3-5 tags"],"body_html":"clean semantic HTML; NO FAQ heading; no wrapper; no inline styles","faq":[{{"q":"...","a":"..."}}]}}"""
    return parse_json(claude(prompt, max_tokens=11000))


def run_refresh(url, theme=None, dry=False, base="A"):
    print(f"1/5 fetching live post ({_slug_from_url(url)})..."); post = fetch_ghost_post(_slug_from_url(url))
    print(f"   {post['title']} [{post['status']}]")
    print("2/5 reading slipped keywords..."); kws = slipped_keywords_for(url)
    print(f"   {len(kws)} lost page-1 keywords for this page")
    gd = ground(theme)
    print("3/5 refreshing draft..."); art = draft_refresh(post, kws, gd["facts"]); print(f"   {art['title']}")
    print("4/5 QA (agent review gate)...")
    try:
        art = qa(art, gd["facts"], max_tokens=12000)
    except Exception as e:
        print(f"   ! QA pass skipped ({type(e).__name__}); using drafted copy")
    words, tbl, faqs = len(art["body_html"].split()), art["body_html"].count("<table"), len(art.get("faq", []))
    if dry:
        print(f"\n[dry] would update {url} IN PLACE · {words} words · tables:{tbl} · FAQs:{faqs}\n   meta: {art['meta_description']}")
        return
    bk = _backup_post(post); print(f"   backup: {bk}")
    print("5/5 updating live post in place (same URL)..."); out = update_post_inplace(post, art)
    print(f"\n✅ Updated LIVE ({out.get('status')}), same URL: {out.get('url') or url}\n   editor: {out['admin']}\n   {words} words · tables:{tbl} · FAQs:{faqs} · {len(kws)} target keywords · revert from {bk.name}")


def run(keyword, theme=None, dry=False, base="A"):
    print(f"1/5 grounding ({theme or 'topical'})..."); gd = ground(theme)
    print("2/5 internal links..."); links = internal_links()
    print("3/5 drafting..."); art = draft(keyword, gd["facts"], links); print(f"   {art['title']}")
    print("4/5 QA..."); art = qa(art, gd["facts"])
    tbl, words, faqs = art["body_html"].count("<table"), len(art["body_html"].split()), len(art.get("faq", []))
    if dry:
        print(f"\n[dry] {words} words · tables:{tbl} · FAQs:{faqs} · meta: {art['meta_description']}")
        return
    print("5/5 cover + draft..."); cover = visuals.cover_via_citation(art["title"], art.get("cover_subtitle", ""), base)
    out = create_draft(art, visuals.ghost_upload(cover))
    record_target(keyword, out["admin"])
    print(f"\n✅ Draft: {out['admin']}\n   {words} words · tables:{tbl} · FAQs:{faqs}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("keyword", nargs="?", help="target keyword (omit when using --refresh)")
    ap.add_argument("--refresh", metavar="URL", help="refresh a decayed post by its live URL (recovery mode)")
    ap.add_argument("--data", default=None, help=f"grounding theme: {list(GROUNDERS)}")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--base", default="A", choices=["A", "B"])
    a = ap.parse_args()
    if a.refresh:
        run_refresh(a.refresh, a.data, a.dry, a.base)
    else:
        if not a.keyword:
            ap.error("keyword is required unless --refresh URL is given")
        run(a.keyword, a.data, a.dry, a.base)
