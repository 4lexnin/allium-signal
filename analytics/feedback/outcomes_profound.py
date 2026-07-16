#!/usr/bin/env python3
"""
Outcome adapter: Profound (GEO / AI-answer visibility).  Run with:
    python3 outcomes_profound.py            # auto-reads newest CSV in imports/profound/
    python3 outcomes_profound.py <path.csv>

Profound has no public export API on our plan, so this reads the manual CSV export
("Raw data with citations") dropped into analytics/feedback/imports/profound/.
It answers the GEO half of the KPI — are we *mentioned and cited* in AI answers
(ChatGPT / Perplexity / Google AI Overviews) for our target topics?

Two signals in the export:
  • BRAND share-of-voice — the `mentioned?` / `position` / `mentions` columns
    (which brands the answer names). This is Profound's core visibility metric.
  • CITATION share — the citation_N URL columns (which domains the engine links).

Saves a "profound" snapshot so the loop keeps daily history like every other source.
"""

import csv
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

import config
import snapshots

csv.field_size_limit(10 ** 8)   # `response` column holds full multi-line answers

IMPORT_DIR = config.FEEDBACK_DIR / "imports" / "profound"

# Allium's aliases + a light alias map so the competitor leaderboard doesn't
# fragment ("Dune" vs "Dune Analytics"). Extend as new spellings show up.
_ALLIUM = {"allium", "allium labs", "allium.so"}
_ALIAS = {
    "allium labs": "Allium", "dune analytics": "Dune", "arkham intelligence": "Arkham",
    "flipside crypto": "Flipside", "the graph protocol": "The Graph",
    "trm": "TRM Labs", "coin metrics": "Coin Metrics",
}


def _find_import(explicit: str | None):
    if explicit:
        return config.Path(explicit)
    cands = sorted(IMPORT_DIR.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not cands:
        raise FileNotFoundError(f"No CSV in {IMPORT_DIR} — drop a Profound export there.")
    return cands[0]


def _brand_key(raw: str) -> str | None:
    b = raw.strip()
    if not b:
        return None
    low = b.lower()
    if low in _ALLIUM or "allium" in low:
        return "Allium"
    return _ALIAS.get(low, b)


def _iso_week(d: str) -> str | None:
    try:
        iso = datetime.strptime(d, "%Y-%m-%d").isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    except Exception:
        return None


def _pct(a, b):
    return round(a / b * 100, 1) if b else None


def run(csv_path: str | None = None, save: bool = True) -> dict:
    path = _find_import(csv_path)

    prompts = 0
    allium_mentions = 0
    positions = []                      # Allium's rank in the answer, when mentioned
    dates = set()

    plat = defaultdict(lambda: {"prompts": 0, "mentioned": 0})
    topic = defaultdict(lambda: {"prompts": 0, "mentioned": 0})
    week_vis = defaultdict(lambda: {"prompts": 0, "mentioned": 0})
    week_cit = defaultdict(lambda: {"allium": 0, "total": 0})

    brand_sov = Counter()               # responses that name each brand (per-answer presence)
    cit_domains = Counter()             # citation URLs by domain
    allium_citations = 0
    total_citations = 0

    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            d = (row.get("date") or "").strip()
            if not d:
                continue
            prompts += 1
            dates.add(d)
            wk = _iso_week(d)
            p = row.get("platform") or "—"
            t = (row.get("topic") or "—").strip()

            mentioned = (row.get("mentioned?") or "").strip().lower() == "yes"
            plat[p]["prompts"] += 1
            topic[t]["prompts"] += 1
            if wk:
                week_vis[wk]["prompts"] += 1
            if mentioned:
                allium_mentions += 1
                plat[p]["mentioned"] += 1
                topic[t]["mentioned"] += 1
                if wk:
                    week_vis[wk]["mentioned"] += 1
                m = re.match(r"#?(\d+)", (row.get("position") or "").strip())
                if m:
                    positions.append(int(m.group(1)))

            # brand share of voice — dedup within a single answer
            brands = {_brand_key(b) for b in (row.get("normalized_mentions") or "").split(",")}
            for b in brands:
                if b:
                    brand_sov[b] += 1

            # citation share — count domains, dedup within a single answer
            row_domains = set()
            for i in range(1, 35):
                c = (row.get(f"citation_{i}") or "").strip()
                if not c:
                    continue
                dom = re.sub(r"^https?://(www\.)?", "", c).split("/")[0].lower()
                if dom:
                    row_domains.add(dom)
            for dom in row_domains:
                cit_domains[dom] += 1
                total_citations += 1
                is_allium = "allium" in dom
                if is_allium:
                    allium_citations += 1
                if wk:
                    week_cit[wk]["total"] += 1
                    if is_allium:
                        week_cit[wk]["allium"] += 1

    drange = sorted(dates)
    total_sov = sum(brand_sov.values())

    # brand leaderboard (share of voice) — Allium's rank among all named brands
    leaderboard = brand_sov.most_common()
    brands_out = [{"brand": b, "mentions": c, "sov_pct": _pct(c, total_sov)}
                  for b, c in leaderboard[:15]]
    allium_rank = next((i + 1 for i, (b, _) in enumerate(leaderboard) if b == "Allium"), None)

    # citation leaderboard (domains) — exclude allium from the "competitor" list
    comp_domains = [{"domain": d, "citations": c, "share_pct": _pct(c, total_citations)}
                    for d, c in cit_domains.most_common() if "allium" not in d][:12]

    # topic winners / losers (need enough volume to be meaningful)
    topic_rows = [{"topic": t, "prompts": v["prompts"], "visibility_pct": _pct(v["mentioned"], v["prompts"])}
                  for t, v in topic.items() if v["prompts"] >= 5]
    topic_rows.sort(key=lambda r: r["visibility_pct"] or 0, reverse=True)

    trend = [{"k": wk,
              "visibility_pct": _pct(week_vis[wk]["mentioned"], week_vis[wk]["prompts"]),
              "citation_share_pct": _pct(week_cit[wk]["allium"], week_cit[wk]["total"]),
              "prompts": week_vis[wk]["prompts"]}
             for wk in sorted(week_vis)]

    out = {
        "range": [drange[0], drange[-1]] if drange else None,
        "source_file": path.name,
        "platforms": sorted(plat),
        "totals": {
            "prompts": prompts,
            "mentioned": allium_mentions,
            "visibility_pct": _pct(allium_mentions, prompts),
            "avg_position": round(sum(positions) / len(positions), 1) if positions else None,
            "sov_rank": allium_rank,
            "sov_pct": _pct(brand_sov.get("Allium", 0), total_sov),
            "allium_citations": allium_citations,
            "total_citations": total_citations,
            "citation_share_pct": _pct(allium_citations, total_citations),
        },
        "by_platform": {p: {"prompts": v["prompts"], "visibility_pct": _pct(v["mentioned"], v["prompts"])}
                        for p, v in sorted(plat.items())},
        "brands": brands_out,
        "competitor_citations": comp_domains,
        "topics_top": topic_rows[:8],
        "topics_bottom": [r for r in topic_rows[::-1] if r["visibility_pct"] is not None][:8],
        "trend": trend,
        "pulled_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if save:
        snapshots.save("profound", out)
    return out


if __name__ == "__main__":
    d = run(sys.argv[1] if len(sys.argv) > 1 else None)
    t = d["totals"]
    print(f"Profound snapshot saved from {d['source_file']} "
          f"(range {d['range'][0]}..{d['range'][1]}, {d['platforms']}).")
    print(f"Visibility: {t['visibility_pct']}% of {t['prompts']:,} prompts mention Allium "
          f"(avg position #{t['avg_position']}).")
    print(f"Brand share of voice: {t['sov_pct']}% — rank #{t['sov_rank']} among all named brands.")
    print(f"Citation share: {t['citation_share_pct']}% ({t['allium_citations']:,}/{t['total_citations']:,} citations).")
    print("\nTop brands by share of voice:")
    for b in d["brands"][:10]:
        me = "  ← us" if b["brand"] == "Allium" else ""
        print(f"  {b['sov_pct']:>5}%  {b['mentions']:>4}  {b['brand']}{me}")
    print("\nWeakest topics (lowest visibility — content gaps):")
    for r in d["topics_bottom"][:6]:
        print(f"  {r['visibility_pct']:>5}%  ({r['prompts']} prompts)  {r['topic'][:52]}")
