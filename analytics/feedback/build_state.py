#!/usr/bin/env python3
"""
build_state.py — assemble state.json as a FUNNEL: reach -> traffic -> conversion.

Each stage carries a headline, a weekly+monthly time-series where we have history,
and top performers. Stages we can't yet source live carry an explicit
{status:"pending", note:...} so the dashboard shows honest placeholders that fill
as access lands (GA4 for traffic + conversion-rate; LinkedIn/X APIs for impressions).

Live today: conversion (HubSpot gates, with real historical trend) + X engagement
(from stored snapshot). Pending: traffic (GA4), impressions/LinkedIn (social APIs).
"""

import json
import re
from datetime import datetime, timezone

import config
import inventory
import snapshots
import benchmark
import outcomes_hubspot
import outcomes_gates
import content_decay


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _trim_post(e):
    return {"title": e["title"], "url": e["url"], "engagement": e["perf"],
            "velocity": e["velocity"], "age_days": e["age_days"],
            "impressions": (e.get("metrics") or {}).get("impressions")}


def _bucket_daily(daily):
    by_month, by_week = {}, {}
    for d, n in daily.items():
        try:
            iso = datetime.fromisoformat(d).isocalendar()
        except Exception:
            continue
        by_month[d[:7]] = by_month.get(d[:7], 0) + n
        wk = f"{iso[0]}-W{iso[1]:02d}"
        by_week[wk] = by_week.get(wk, 0) + n
    return by_month, by_week


def _last_vs_prior(daily, n):
    keys = sorted(daily)
    return sum(daily[k] for k in keys[-n:]), sum(daily[k] for k in keys[-2 * n:-n])


def _funnel(traffic, conversion, gran):
    tr = traffic.get(f"by_{gran}", {})
    vi = traffic.get(f"visits_by_{gran}", {})
    su = conversion.get(f"by_{gran}", {})
    keys = sorted(set(tr) | set(vi) | set(su))
    return [{"k": k, "traffic": tr.get(k, 0), "visits": vi.get(k, 0), "subs": su.get(k, 0)} for k in keys]


def _label_page(p):
    path = p.get("path", "")
    kind = "blog" if path.startswith("/blog") else "report" if path.startswith("/reports") else "page"
    return {**p, "kind": kind}


_STOP = {"the", "of", "a", "and", "in", "q1", "q2", "q3", "q4", "2024", "2025", "2026",
         "report", "gate", "situation", "study"}


def _tokens(s):
    out = set()
    for t in re.findall(r"[a-z0-9]+", s.lower()):
        if t in _STOP or len(t) <= 2:
            continue
        out.add(t[:-1] if t.endswith("s") and len(t) > 4 else t)   # light plural stemming
    return out


def _conversion_rate(conversion, ga4):
    if not ga4:
        return {"status": "pending", "note": "Conversion rate pending GA4 report-page views."}
    views = ga4.get("report_views", {})
    by_month = conversion.get("by_month", {})
    subs_90 = sum(v for _, v in sorted(by_month.items())[-3:])
    sess_90 = (ga4.get("traffic", {}).get("90d", {}) or {}).get("sessions") or 0
    gate_visits_90 = sum(views.values())   # report-page views (intent-to-download denominator)
    per = []
    for r in conversion.get("reports", []):
        rt = _tokens(r["report"])
        best, bn = None, 0
        for path in views:
            nsh = len(rt & _tokens(path))
            # most shared tokens wins; ties broken by higher views (the primary page)
            if nsh > bn or (nsh == bn and nsh > 0 and best and (views.get(path) or 0) > (views.get(best) or 0)):
                bn, best = nsh, path
        v = views.get(best) if bn >= 1 else None
        subs_r = sum(x for _, x in sorted(r.get("by_month", {}).items())[-3:]) or r["submissions"]
        # only a valid rate when the report page is GA4-tracked and views >= submissions
        per.append({"report": r["report"], "submissions": r["submissions"], "views": v,
                    "rate": round(subs_r / v * 100, 1) if (v and subs_r <= v) else None})
    return {"status": "live",
            "site_wide_pct": round(subs_90 / sess_90 * 100, 2) if sess_90 else None,
            "gate_conv_pct": round(subs_90 / gate_visits_90 * 100, 1) if gate_visits_90 else None,
            "gate_visits_90": gate_visits_90,
            "subs_90d": subs_90, "sessions_90d": sess_90, "per_report": per}


def _reach_trend(assets, x_metrics):
    by_m, by_w = {}, {}
    for a in assets:
        if a["type"] != "x":
            continue
        impr = (x_metrics.get(a["asset_id"]) or {}).get("impressions")
        pub = (a.get("published_at") or "")[:10]
        if impr is None or not pub:
            continue
        try:
            iso = datetime.strptime(pub, "%Y-%m-%d").isocalendar()
        except Exception:
            continue
        by_m[pub[:7]] = by_m.get(pub[:7], 0) + impr
        wk = f"{iso[0]}-W{iso[1]:02d}"
        by_w[wk] = by_w.get(wk, 0) + impr
    return {"month": [{"k": k, "x": by_m[k], "li": None} for k in sorted(by_m)],
            "week": [{"k": k, "x": by_w[k], "li": None} for k in sorted(by_w)]}


def _report_actions(reports):
    rated = [r for r in reports if r.get("views") and r.get("rate") is not None]
    if rated:
        rates = sorted(r["rate"] for r in rated)
        views = sorted(r["views"] for r in rated)
        avg_rate = sum(rates) / len(rates)
        med_views = views[len(views) // 2]
        target = rates[int(len(rates) * 0.75)]   # a "good gate" = 75th-pctile conversion
    for r in reports:
        if not (r.get("views") and r.get("rate") is not None):
            r["action"], r["leads_left"] = "untracked", None
            continue
        hi_rate, hi_views = r["rate"] >= avg_rate, r["views"] >= med_views
        r["action"] = ("working" if hi_rate and hi_views else "promote" if hi_rate
                       else "fix" if hi_views else "low")
        r["leads_left"] = (round((target - r["rate"]) / 100 * r["views"])
                           if r["action"] == "fix" and target > r["rate"] else None)
    return reports


def _keyword_progress(gsc):
    try:
        targets = json.loads(config.KEYWORD_TARGETS_PATH.read_text())
    except Exception:
        return []
    allq = gsc.get("all_queries", {})
    hist = snapshots.history("gsc")
    prior = (hist[0]["metrics"].get("all_queries") or {}) if len(hist) >= 2 else {}
    out = []
    for t in targets:
        kw = (t.get("keyword") or "").lower()
        cur, old = allq.get(kw), prior.get(kw)
        pos = cur["position"] if cur else None
        oldpos = old["position"] if old else None
        delta = round(oldpos - pos, 1) if (oldpos and pos) else None   # +ve = moved up
        status = ("not ranking yet" if pos is None else "won" if pos <= 10
                  else "climbing" if (delta or 0) > 0.5 else "slipping" if (delta or 0) < -0.5 else "tracking")
        out.append({"keyword": t.get("keyword"), "draft": t.get("status") == "draft", "position": pos,
                    "delta": delta, "status": status, "impressions": (cur or {}).get("impressions")})
    out.sort(key=lambda r: (r["position"] is None, r["position"] or 999))
    return out


def build():
    avail = config.availability()

    # ── collect ───────────────────────────────────────────────────────────────
    hs = {}
    conversion = {}
    if avail["hubspot"]:
        try:
            hs = outcomes_hubspot.run(save_snapshot=True)
        except Exception as e:
            print(f"  ! hubspot: {e}")
        try:
            conversion = outcomes_gates.run()
        except Exception as e:
            print(f"  ! gates: {e}")
    x_metrics = (snapshots.latest("x") or {}).get("metrics", {})
    x_snap_date = (snapshots.latest("x") or {}).get("date")
    ga4 = (snapshots.latest("ga4") or {}).get("metrics") or {}
    gsc = (snapshots.latest("gsc") or {}).get("metrics") or {}
    ahrefs = (snapshots.latest("ahrefs_ranks") or {}).get("metrics") or {}
    geo_snap = (snapshots.latest("profound") or {}).get("metrics") or {}

    assets = inventory.collect()
    bench = benchmark.analyze(assets, {"x": x_metrics})
    xc = bench["channels"]["x"]
    x_top = sorted([e for e in bench["assets"] if e["type"] == "x" and e["perf"] is not None],
                   key=lambda e: (e.get("metrics") or {}).get("impressions") or e["perf"] or 0, reverse=True)[:8]
    impr_vals = [v["impressions"] for v in x_metrics.values()
                 if isinstance(v, dict) and v.get("impressions") is not None]
    x_impr_total = sum(impr_vals) if impr_vals else None

    # ── ① REACH ─────────────────────────────────────────────────────────────
    reach = {
        "status": "live" if x_impr_total else "partial",
        "x": {
            "impressions_total": x_impr_total,
            "impr_measured": len(impr_vals),
            "engagement_total": xc.get("total"),
            "avg": xc.get("avg"),
            "measured": xc.get("measured"),
            "snapshot_date": x_snap_date,
            "top_posts": [_trim_post(e) for e in x_top],
            "note": "X impressions + engagement live (organic_metrics, Pay Per Use). LinkedIn pending scope review.",
        },
        "linkedin": {"status": "pending",
                     "note": "Impressions + engagement pending LinkedIn Community Management API (scope in review)."},
        "trend": _reach_trend(assets, x_metrics),
    }

    # ── ② TRAFFIC ────────────────────────────────────────────────────────────
    if ga4:
        tmonth, tweek = _bucket_daily(ga4.get("daily", {}))
        vmonth, vweek = _bucket_daily(ga4.get("report_daily", {}))
        last28, prior28 = _last_vs_prior(ga4.get("daily", {}), 28)
        traffic = {
            "status": "live",
            "sessions_28d": (ga4.get("traffic", {}).get("28d", {}) or {}).get("sessions"),
            "users_28d": (ga4.get("traffic", {}).get("28d", {}) or {}).get("users"),
            "sessions_delta_pct": round((last28 - prior28) / prior28 * 100) if prior28 else None,
            "by_month": tmonth, "by_week": tweek, "visits_by_month": vmonth, "visits_by_week": vweek,
            "top_pages": [_label_page(p) for p in ga4.get("top_pages", [])[:12]],
        }
    else:
        traffic = {"status": "pending", "note": "Sessions + top pages pending GA4 access grant."}

    # ── ③ CONVERSION ─────────────────────────────────────────────────────────
    stages = hs.get("stages", {}) or {}
    rate = _conversion_rate(conversion, ga4)
    reports = (rate.get("per_report") if rate.get("status") == "live"
               else [{"report": r["report"], "submissions": r["submissions"]} for r in conversion.get("reports", [])])
    conversion_out = {
        "status": "live",
        "total_submissions": conversion.get("total_submissions"),
        "by_month": conversion.get("by_month", {}),
        "by_week": conversion.get("by_week", {}),
        "reports": _report_actions(sorted(reports, key=lambda r: r.get("submissions") or 0, reverse=True)[:12]),
        "rate": {k: v for k, v in rate.items() if k != "per_report"},
        "funnel_trend": {"month": _funnel(traffic, conversion, "month"),
                         "week": _funnel(traffic, conversion, "week")} if ga4 else {},
        "pipeline": {"mql": stages.get("marketingqualifiedlead"),
                     "opportunity": stages.get("opportunity"),
                     "customer": stages.get("customer"),
                     "new_contacts_30d": hs.get("new_contacts_30d")},
    }

    # ── secondary: content volume (not hero) ─────────────────────────────────
    def shipped(n):
        return sum(1 for a in assets if (a.get("age_days") or 9999) <= n)
    content = {
        "blog": sum(1 for a in assets if a["type"] == "blog"),
        "x": sum(1 for a in assets if a["type"] == "x"),
        "linkedin": sum(1 for a in assets if a["type"] == "linkedin"),
        "shipped_7d": shipped(7), "shipped_30d": shipped(30),
        "top_blog": [b for b in ga4.get("blog_pages", []) if b["path"] != "/blog/"][:10],
        "decay": content_decay.classify(assets, ga4, gsc, ahrefs),
        "ahrefs_keywords": len(ahrefs),
        "keyword_progress": _keyword_progress(gsc),
    }

    search = ({"status": "live", "totals": gsc.get("totals", {}),
               "top_queries": gsc.get("top_queries", [])[:8],
               "striking_distance": gsc.get("striking_distance", [])[:10],
               "range": gsc.get("range")}
              if gsc else {"status": "pending", "note": "Pending GSC owner-add of the service account."})

    # keyword footprint from GSC (Google's own data) — Ahrefs' 3rd-party index
    # only sees ~28 of allium.so's keywords, so it badly undercounts. GSC is truth.
    allq = gsc.get("all_queries", {})
    kw_total = len(allq)
    kw_page1 = sum(1 for v in allq.values() if (v.get("position") or 99) <= 10)
    kw_top3 = sum(1 for v in allq.values() if (v.get("position") or 99) <= 3)
    seo = ({"trend": gsc.get("search_trend", []), "footprint_trend": gsc.get("footprint_trend", []),
            "footprint_decay": gsc.get("footprint_decay", {}),
            "keywords": kw_page1, "keywords_total": kw_total,
            "keywords_top3": kw_top3, "ahrefs_tracked": len(ahrefs), "totals": gsc.get("totals", {})}
           if gsc else {"trend": [], "footprint_trend": [], "footprint_decay": {}, "keywords": 0,
                        "keywords_total": 0, "keywords_top3": 0, "ahrefs_tracked": len(ahrefs)})

    # ── GEO — AI-answer visibility (Profound) ─────────────────────────────────
    geo = ({"status": "live", **geo_snap}
           if geo_snap else {"status": "pending",
                             "note": "Drop a Profound CSV export in imports/profound/ and run outcomes_profound.py."})

    notes = ["Reach (X) + traffic + conversion + search all live (X + GA4 + HubSpot + GSC).",
             "LinkedIn impressions pending scope review (X impressions live via Pay Per Use)."]

    return {
        "generated_at": _now_iso(),
        "availability": avail,
        "loop_health": {
            "conversion_history_months": len(conversion.get("by_month", {})),
            "x_snapshot_date": x_snap_date,
            "notes": notes,
        },
        "reach": reach,
        "traffic": traffic,
        "conversion": conversion_out,
        "search": search,
        "seo": seo,
        "geo": geo,
        "content": content,
    }


if __name__ == "__main__":
    state = build()
    config.STATE_PATH.write_text(json.dumps(state, indent=2))
    c = state["conversion"]
    print(f"\nstate.json written -> {config.STATE_PATH}")
    print(f"  REACH: X eng {state['reach']['x']['engagement_total']} (LinkedIn+impressions pending)")
    print(f"  TRAFFIC: {state['traffic']['status']}")
    print(f"  CONVERSION: {c['total_submissions']} submissions, {len(c['reports'])} reports, "
          f"months {sorted(c['by_month'])}, MQL {c['pipeline']['mql']}")
    g = state["geo"]
    if g.get("status") == "live":
        gt = g["totals"]
        print(f"  GEO: {gt['visibility_pct']}% AI-answer visibility · SOV rank #{gt['sov_rank']} · "
              f"{gt['citation_share_pct']}% citation share")