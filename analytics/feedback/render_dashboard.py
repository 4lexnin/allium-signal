#!/usr/bin/env python3
"""
render_dashboard.py — Allium Marketing Funnel dashboard from state.json.
Two tabs: EXEC (outcomes) and CONTENT OPS (engine internals). House style
(Container Catalog): light+airy, thin cards, pill tags, mono, light/dark toggle.

Exec:  Traffic + Conversion heroes -> conversion funnel over time -> reach
(impressions) over time -> report actions (promote/fix/working) -> keyword progress.
Ops:   social leaderboard, winners/losers decay, striking-distance backlog.
"""

import json
import html
from datetime import datetime
import config


def n(x):
    return f"{x:,}" if isinstance(x, (int, float)) and x is not None else "—"


def esc(s):
    return html.escape(str(s or ""))


def compact(x):
    if not isinstance(x, (int, float)) or x is None:
        return "—"
    if abs(x) >= 1_000_000:
        return f"{x / 1e6:.1f}M"
    if abs(x) >= 100_000:
        return f"{round(x / 1000):,}K"
    return f"{x:,}"


def _mom(by_month, current_month):
    ks = sorted(k for k in by_month if k != current_month)
    if len(ks) < 2:
        return (ks[-1], by_month[ks[-1]], None) if ks else (None, None, None)
    a, b = by_month[ks[-1]], by_month[ks[-2]]
    return ks[-1], a, (round((a - b) / b * 100) if b else None)


def delta_span(pct, suffix=""):
    if pct is None:
        return ""
    cls, arr = ("up", "▲") if pct > 0 else ("down", "▼")
    return f"<span class='{cls}'>{arr} {abs(pct)}%</span> {suffix}"


def stage_card(kind, badge, title, big, sub, note):
    return f"""<div class="stage {kind}">
      <div class="stage-head"><span class="stage-title">{title}</span><span class="badge {kind}">{badge}</span></div>
      <div class="stage-big">{big}</div><div class="stage-sub">{sub}</div>
      <div class="stage-note">{note}</div></div>"""


def report_action_rows(reports):
    if not reports:
        return "<tr><td colspan='5' class='muted'>No data.</td></tr>"
    pri = {"fix": 0, "promote": 1, "working": 2, "low": 3, "untracked": 4}
    ordered = sorted(reports, key=lambda r: (pri.get(r.get("action"), 5), -(r.get("leads_left") or 0)))
    out = ""
    for r in ordered:
        act = r.get("action", "untracked")
        rate = f"{r['rate']}%" if r.get("rate") is not None else "—"
        leads = f"<span class='leadhint'>~{n(r['leads_left'])} leads left</span>" if r.get("leads_left") else ""
        out += (f"<tr><td class='rep'>{esc(r['report'])}</td><td class='num'>{n(r['submissions'])}</td>"
                f"<td class='num'>{n(r.get('views'))}</td><td class='num'>{rate}</td>"
                f"<td><span class='act {act}'>{act}</span> {leads}</td></tr>")
    return out


def keyword_rows(kws):
    if not kws:
        return "<tr><td colspan='4' class='muted'>No targets yet.</td></tr>"
    out = ""
    for k in kws:
        pos = f"#{k['position']}" if k.get("position") else "—"
        d = k.get("delta")
        trend = (f"<span class='up'>▲ {d}</span>" if (d or 0) > 0
                 else f"<span class='down'>▼ {abs(d)}</span>" if d else "<span class='muted'>—</span>")
        st = k["status"]
        draft = " <span class='draftbadge'>draft</span>" if k.get("draft") else ""
        out += (f"<tr><td class='rep'>{esc(k['keyword'])}{draft}</td><td class='num'>{pos}</td>"
                f"<td class='num'>{trend}</td><td><span class='kw {st.split()[0]}'>{esc(st)}</span></td></tr>")
    return out


def blog_rows(posts):
    if not posts:
        return "<tr><td colspan='3' class='muted'>No data.</td></tr>"
    return "".join(
        f"<tr><td class='pt'>{esc(p.get('title') or p.get('path'))}</td>"
        f"<td class='num'>{n(p.get('sessions'))}</td><td class='num'>{n(p.get('new_users'))}</td></tr>" for p in posts)


def post_rows(posts):
    if not posts:
        return "<tr><td colspan='3' class='muted'>No data.</td></tr>"
    return "".join(
        f"<tr><td class='pt'><a href='{esc(p['url'])}' target='_blank'>{esc(p['title']) or '(no text)'}</a></td>"
        f"<td class='num'>{n(p.get('impressions'))}</td><td class='num'>{n(p.get('engagement'))}</td></tr>" for p in posts)


def decay_section(s):
    d = s.get("content", {}).get("decay", {})
    win, los = d.get("winners", []), d.get("losers", [])

    def rows(items, empty):
        if not items:
            return f"<tr><td colspan='3' class='muted'>{empty}</td></tr>"
        return "".join(
            f"<tr><td class='pt'><a href='{esc(r['url'])}' target='_blank'>{esc(r['title'])[:54]}</a></td>"
            f"<td class='num'>{n(r['sessions'])}</td><td class='num'>{('#'+str(r['position'])) if r.get('position') else '—'}</td></tr>"
            for r in items[:8])
    return (f"<div class='card'><div class='sec'>WINNERS — GRADUATE <span class='cnt'>{len(win)}</span></div>"
            f"<div class='sub'>promote · internal-link · refresh</div>"
            f"<table><thead><tr><th>Post</th><th class='num'>28d sess</th><th class='num'>Pos</th></tr></thead>"
            f"<tbody>{rows(win, 'None yet.')}</tbody></table></div>"
            f"<div class='card'><div class='sec'>LOSERS — PRUNE <span class='cnt'>{len(los)}</span></div>"
            f"<div class='sub'>unpublish or rework · 90d+ no traction</div>"
            f"<table><thead><tr><th>Post</th><th class='num'>28d sess</th><th class='num'>Pos</th></tr></thead>"
            f"<tbody>{rows(los, 'None flagged.')}</tbody></table></div>")


def striking_panel(s):
    sc = s.get("search", {})
    if sc.get("status") != "live":
        return "<div class='card ghost'><div class='sec'>SEARCH (GSC)</div><p class='muted'>Pending.</p></div>"
    rows = "".join(
        f"<tr><td class='mono'>{esc(q['key'])}</td><td class='num'>{n(q['position'])}</td><td class='num'>{n(q['impressions'])}</td></tr>"
        for q in sc.get("striking_distance", [])) or "<tr><td colspan='3' class='muted'>none</td></tr>"
    t = sc.get("totals", {})
    return (f"<div class='card'><div class='sec'>STRIKING-DISTANCE TARGETS</div>"
            f"<div class='sub'>GSC · {n(t.get('clicks'))} clicks / pos {t.get('position')} · non-brand #5-20 = write these</div>"
            f"<table><thead><tr><th>Query</th><th class='num'>Pos</th><th class='num'>Impr</th></tr></thead><tbody>{rows}</tbody></table></div>")


def _short_url(u):
    return esc(u.replace("https://www.allium.so", "").replace("https://allium.so", "")
               .replace("https://docs.allium.so", "docs:").replace("https://", "") or "/")


def decay_panel(s):
    d = s.get("seo", {}).get("footprint_decay", {})
    pages = d.get("pages", [])
    if not pages:
        return ("<div class='card ghost'><div class='sec'>FELL OFF PAGE 1</div>"
                "<p class='muted' style='font-size:12px'>Pending GSC history.</p></div>")
    page_rows = "".join(
        f"<tr><td class='pt'><a href='{esc(p['page'])}' target='_blank'>{_short_url(p['page'])[:56]}</a></td>"
        f"<td class='num'>{n(p['lost'])}</td><td class='num'>{n(p['impressions'])}</td></tr>"
        for p in pages)
    kw_rows = "".join(
        f"<tr><td class='mono'>{esc(k['query'])[:40]}</td>"
        f"<td class='num'>#{k['base']:.0f} → {('#'+format(k['now'],'.0f')) if k.get('now') else 'gone'}</td>"
        f"<td class='num'>{n(k['impressions'])}</td></tr>"
        for k in d.get("keywords", [])) or "<tr><td colspan='3' class='muted'>none</td></tr>"
    br, nr = d.get("base_range", ["", ""]), d.get("now_range", ["", ""])
    return (f"""<div class="card"><div class="sec">FELL OFF PAGE 1 — REFRESH THESE <span class="cnt">{n(d.get('total_slipped'))} kw</span></div>
      <div class="sub">non-brand keywords that were top-10 in {esc(br[0])}→{esc(br[1])} and have since slipped · refresh &gt; rewrite</div>
      <div class="grid2" style="margin-top:14px">
        <div><div class="chart-lbl">Pages losing the most page-1 keywords</div>
          <table><thead><tr><th>Page</th><th class="num">Lost</th><th class="num">Impr</th></tr></thead><tbody>{page_rows}</tbody></table></div>
        <div><div class="chart-lbl">Top slipped keywords (by impressions)</div>
          <table><thead><tr><th>Query</th><th class="num">Was → Now</th><th class="num">Impr</th></tr></thead><tbody>{kw_rows}</tbody></table></div>
      </div></div>""")


def seo_panel(s):
    seo = s.get("seo", {})
    content = s.get("content", {})
    kp = content.get("keyword_progress", [])
    kp_won = sum(1 for k in kp if k["status"] == "won")
    footprint = seo.get("keywords")
    tot = seo.get("totals", {})
    rng = s.get("search", {}).get("range") or ["", ""]

    # MoM movement from complete months only (exclude the current partial month)
    cur_month = s["generated_at"][:7]
    complete = [r for r in seo.get("trend", []) if r["k"] != cur_month]
    def mom(metric):
        if len(complete) < 2:
            return None
        a, b = complete[-1][metric], complete[-2][metric]
        return round((a - b) / b * 100) if b else None
    impr_d, clk_d = mom("impressions"), mom("clicks")

    return (f"""<div class="card"><div class="card-head"><div>
        <div class="sec">SEO — ORGANIC SEARCH <span class="cnt">{kp_won}/{len(kp)} targets won</span></div>
        <div class="sub">GSC organic search + target-keyword rank tracking · {esc(rng[0])}→{esc(rng[1])} · are we growing the footprint we target?</div></div></div>
      <div class="kpis">
        <div class="kpi"><div class="gk-big">{n(footprint)}</div><div class="gk-lbl">keywords on page 1<br><span class="muted">{n(seo.get('keywords_total'))} ranking total · {n(seo.get('keywords_top3'))} in top 3 (GSC)</span></div></div>
        <div class="kpi"><div class="gk-big">{compact(tot.get('impressions'))}</div><div class="gk-lbl">impressions · 28d<br><span class="muted">{delta_span(impr_d, 'vs prior month') or 'avg pos ' + str(tot.get('position', '—'))}</span></div></div>
        <div class="kpi"><div class="gk-big">{compact(tot.get('clicks'))}</div><div class="gk-lbl">organic clicks · 28d<br><span class="muted">{delta_span(clk_d, 'vs prior month') or ('CTR ' + str(tot.get('ctr', '—')) + '%')}</span></div></div>
      </div>
      <div class="chart-lbl">Keywords on page 1 by month — footprint growth</div>
      <div id="seo-chart"></div>
      <details class="kw-toggle"><summary>{len(kp)} target keywords · {kp_won} ranking top-10</summary>
        <table><thead><tr><th>Target keyword</th><th class="num">Rank</th><th class="num">Trend</th><th>Status</th></tr></thead>
        <tbody>{keyword_rows(kp)}</tbody></table></details></div>""")


def geo_panel(s):
    g = s.get("geo", {})
    if g.get("status") != "live":
        return ("<div class='card ghost'><div class='sec'>GEO — AI ANSWER VISIBILITY</div>"
                "<p class='muted' style='font-size:12px'>Drop a Profound export in imports/profound/ and run outcomes_profound.py.</p></div>")
    t = g.get("totals", {})
    brand_rows = ""
    for b in g.get("brands", [])[:10]:
        us = " us" if b["brand"] == "Allium" else ""
        brand_rows += (f"<tr class='geo-b{us}'><td class='rep'>{esc(b['brand'])}"
                       f"{' <span class=\"draftbadge\">us</span>' if us else ''}</td>"
                       f"<td class='num'>{b.get('sov_pct')}%</td><td class='num'>{n(b.get('mentions'))}</td></tr>")
    plat_rows = "".join(
        f"<tr><td class='rep'>{esc(p)}</td><td class='num'>{v.get('visibility_pct')}%</td>"
        f"<td class='num'>{n(v.get('prompts'))}</td></tr>"
        for p, v in (g.get("by_platform", {}) or {}).items())
    weak_rows = "".join(
        f"<tr><td class='rep'>{esc(r['topic'])[:46]}</td><td class='num'>{r.get('visibility_pct')}%</td>"
        f"<td class='num'>{n(r.get('prompts'))}</td></tr>"
        for r in g.get("topics_bottom", [])[:6]) or "<tr><td colspan='3' class='muted'>—</td></tr>"
    rng = g.get("range") or ["", ""]
    return (f"""<div class="card"><div class="card-head"><div>
        <div class="sec">GEO — AI ANSWER VISIBILITY <span class="cnt">rank #{t.get('sov_rank')}</span></div>
        <div class="sub">Profound · ChatGPT · Perplexity · Google AI Overviews · {esc(rng[0])}→{esc(rng[1])} · are we named & cited in AI answers?</div></div></div>
      <div class="kpis">
        <div class="kpi"><div class="gk-big">{t.get('visibility_pct')}%</div><div class="gk-lbl">answer visibility<br><span class="muted">{n(t.get('mentioned'))}/{n(t.get('prompts'))} prompts name Allium</span></div></div>
        <div class="kpi"><div class="gk-big">{t.get('sov_pct')}%</div><div class="gk-lbl">brand share of voice<br><span class="muted">#{t.get('sov_rank')} of all brands named</span></div></div>
        <div class="kpi"><div class="gk-big">#{t.get('avg_position')}</div><div class="gk-lbl">avg position when named<br><span class="muted">{t.get('citation_share_pct')}% citation share</span></div></div>
      </div>
      <div class="grid2" style="margin-top:4px">
        <div><div class="chart-lbl">Share of voice — brands named in answers</div>
          <table><thead><tr><th>Brand</th><th class="num">SOV</th><th class="num">Answers</th></tr></thead><tbody>{brand_rows}</tbody></table></div>
        <div><div class="chart-lbl">Weakest topics — visibility gaps to target</div>
          <table><thead><tr><th>Topic</th><th class="num">Vis%</th><th class="num">Prompts</th></tr></thead><tbody>{weak_rows}</tbody></table>
          <div class="chart-lbl" style="margin-top:14px">By engine</div>
          <table><thead><tr><th>Engine</th><th class="num">Vis%</th><th class="num">Prompts</th></tr></thead><tbody>{plat_rows}</tbody></table></div>
      </div></div>""")


def render(s):
    reach, traffic, conv, content = s["reach"], s["traffic"], s["conversion"], s["content"]
    cur_month = s["generated_at"][:7]
    gd = datetime.fromisoformat(s["generated_at"]).date()
    cur_week = f"{gd.isocalendar()[0]}-W{gd.isocalendar()[1]:02d}"
    _, _, conv_pct = _mom(conv.get("by_month", {}), cur_month)
    rate = conv.get("rate", {})

    if traffic.get("status") == "live":
        traffic_card = stage_card("live", "live", "Traffic — site", n(traffic.get("sessions_28d")),
                                  f"sessions · 28d · {delta_span(traffic.get('sessions_delta_pct'), 'vs prior 28d')}",
                                  f"{n(traffic.get('users_28d'))} users")
    else:
        traffic_card = stage_card("pending", "awaiting GA4", "Traffic — site", "—", "Sessions", "Pending GA4")
    gcr = rate.get("gate_conv_pct")
    conv_card = stage_card("live", "live", "Conversion — gates",
                           f"{gcr}%" if gcr is not None else n(conv.get("total_submissions")),
                           f"gate visit → submission · {delta_span(conv_pct, 'submissions MoM')}",
                           f"{n(conv.get('total_submissions'))} submissions · {n(rate.get('gate_visits_90'))} gate visits · {n(conv['pipeline'].get('mql'))} MQL")

    funnel = json.dumps(conv.get("funnel_trend", {"month": [], "week": []}))
    reach_j = json.dumps(reach.get("trend", {"month": [], "week": []}))
    current = json.dumps({"month": cur_month, "week": cur_week})
    notes = " · ".join(esc(x) for x in s["loop_health"]["notes"])
    chips = "".join(f'<span class="chip {"on" if v else "off"}">{esc(k)}</span>' for k, v in s["availability"].items())
    kp = content.get("keyword_progress", [])
    kp_won = sum(1 for k in kp if k["status"] == "won")
    seo = s.get("seo", {})
    # footprint line: complete months only (a partial month undercounts keywords)
    seo_j = json.dumps([r for r in seo.get("footprint_trend", []) if not r.get("partial")])

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Allium — Marketing Funnel</title>
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
:root{{--bg:#f6f6f8;--card:#fff;--border:#eceaef;--ink:#17161c;--mute:#8a8894;--mute2:#b6b4c0;
  --accent:#7B2FBE;--teal:#12a594;--visit:#a45ce0;--pill:#f2f1f5;--pillink:#575561;--good:#16a34a;--bad:#dc2626;--shadow:0 1px 2px rgba(20,18,30,.05);}}
body.dark{{--bg:#0c0b11;--card:#16151c;--border:#26242f;--ink:#f2f1f6;--mute:#8d8b98;--mute2:#4f4d5a;--pill:#211f2a;--pillink:#b6b4c0;--shadow:none;}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:'Manrope',sans-serif;background:var(--bg);color:var(--ink);padding-bottom:56px;-webkit-font-smoothing:antialiased}}
.mono{{font-family:ui-monospace,'SF Mono',Menlo,monospace;font-size:12px}}
.header{{background:var(--card);border-bottom:1px solid var(--border);padding:16px 32px;display:flex;align-items:center;justify-content:space-between}}
.brand{{display:flex;align-items:center;gap:12px}}.brand svg{{color:var(--ink)}}
.brand .t{{font-size:17px;font-weight:800;letter-spacing:-.2px}}.brand .bar{{color:var(--mute2);font-weight:300;font-size:18px}}
.hr{{display:flex;align-items:center;gap:16px}}.email{{font-size:13px;color:var(--mute);font-weight:500}}
.tog{{display:flex;border:1px solid var(--border);border-radius:9px;overflow:hidden}}
.tog button{{background:none;border:none;cursor:pointer;padding:6px 11px;font-size:13px;color:var(--mute)}}.tog button.active{{background:var(--pill);color:var(--ink)}}
.wrap{{max-width:1180px;margin:0 auto;padding:0 32px}}
.banner{{color:var(--mute);font-size:12px;font-weight:500;margin:20px 0}}
.tabs{{display:flex;gap:4px;border:1px solid var(--border);border-radius:10px;padding:3px;width:fit-content;margin-bottom:18px;background:var(--card)}}
.tabs button{{font-family:inherit;font-size:13px;font-weight:700;border:none;background:none;color:var(--mute);padding:7px 18px;border-radius:8px;cursor:pointer}}
.tabs button.active{{background:var(--accent);color:#fff}}
.sec{{font-size:11px;font-weight:700;letter-spacing:.09em;color:var(--mute);text-transform:uppercase;margin-bottom:4px;display:flex;align-items:center;gap:8px}}
.cnt{{background:var(--pill);color:var(--pillink);border-radius:20px;padding:1px 8px;font-size:11px;font-weight:700;letter-spacing:0}}
.heroes{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}
.stage{{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:22px;box-shadow:var(--shadow)}}
.stage-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}}
.stage-title{{font-size:13px;font-weight:800}}
.badge{{font-size:9px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:3px 9px;border-radius:20px;border:1px solid var(--border)}}
.badge.live{{background:#e7f8ee;color:#15803d;border-color:#cdeede}}.badge.pending{{background:var(--pill);color:var(--pillink)}}
.stage-big{{font-size:40px;font-weight:800;line-height:1;letter-spacing:-1px}}
.stage-sub{{font-size:12px;color:var(--mute);margin-top:9px;font-weight:600}}
.stage-note{{font-size:11px;color:var(--mute2);margin-top:13px;padding-top:11px;border-top:1px solid var(--border)}}
.up{{color:var(--good);font-weight:800}}.down{{color:var(--bad);font-weight:800}}
.card{{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:22px;margin-top:16px;box-shadow:var(--shadow)}}
.card.ghost{{border-style:dashed}}
.card-head{{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:16px}}
.card .sub{{font-size:12px;color:var(--mute);font-weight:500;margin-top:2px}}
.tog2 button{{font-family:inherit;font-size:11px;font-weight:700;border:1px solid var(--border);background:var(--card);color:var(--mute);padding:5px 12px;cursor:pointer}}
.tog2 button:first-child{{border-radius:8px 0 0 8px}}.tog2 button:last-child{{border-radius:0 8px 8px 0;border-left:none}}
.tog2 button.active{{background:var(--accent);color:#fff;border-color:var(--accent)}}
.legend{{display:flex;gap:18px;font-size:11px;font-weight:600;color:var(--mute);margin:6px 0 16px}}
.legend .sw{{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:middle}}
.sw.traf{{background:var(--teal)}}.sw.visit{{background:var(--visit)}}.sw.sub{{background:var(--accent)}}
.chart-lbl{{font-size:11px;font-weight:700;color:#3d2f5c;margin:18px 0 6px}}
body.dark .chart-lbl{{color:#c9c7d4}}
.fbarsrow{{display:flex;align-items:flex-end;gap:14px;height:200px}}
.fgroup{{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%}}
.fvals{{display:flex;flex-direction:column;align-items:center;gap:1px;margin-bottom:6px;font-size:10px;font-weight:800;font-variant-numeric:tabular-nums}}
.v-traf{{color:var(--teal)}}.v-visit{{color:var(--visit)}}.v-sub{{color:var(--accent)}}
.stackbar{{width:48px;display:flex;flex-direction:column-reverse;overflow:hidden;border-radius:5px 5px 0 0}}
.stackbar.partial{{opacity:.5}}.seg{{width:100%}}
.seg.sub{{background:var(--accent)}}.seg.visit{{background:var(--visit)}}.seg.traf{{background:var(--teal)}}
.bar-lbl{{font-size:10px;color:var(--mute);margin-top:8px;font-weight:600}}
.lc{{font-size:10px;font-weight:800;fill:var(--teal)}}.xl{{font-size:10px;fill:var(--mute);font-weight:600}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
table{{width:100%;border-collapse:collapse}}
th{{font-size:10px;text-transform:uppercase;letter-spacing:.07em;color:var(--mute);text-align:left;padding:7px 8px;border-bottom:1px solid var(--border)}}
td{{font-size:12.5px;padding:9px 8px;border-bottom:1px solid var(--border)}}tr:last-child td{{border-bottom:none}}
td.num,th.num{{text-align:right;font-weight:700;font-variant-numeric:tabular-nums}}
.rep,.pt{{max-width:320px;font-weight:600}}.pt a{{color:var(--ink);text-decoration:none}}.pt a:hover{{color:var(--accent)}}
.muted{{color:var(--mute2)}}
.act{{font-size:10px;font-weight:800;text-transform:uppercase;letter-spacing:.04em;padding:3px 9px;border-radius:20px}}
.act.fix{{background:#fef3c7;color:#b45309}}.act.promote{{background:#e0edff;color:#1d4ed8}}.act.working{{background:#e7f8ee;color:#15803d}}
.act.low,.act.untracked{{background:var(--pill);color:var(--pillink)}}
.leadhint{{font-size:11px;color:var(--mute);font-weight:600}}
.kw{{font-size:10px;font-weight:800;padding:3px 9px;border-radius:20px}}
.kw.won{{background:#e7f8ee;color:#15803d}}.kw.climbing{{background:#e0edff;color:#1d4ed8}}.kw.slipping{{background:#fde8e8;color:#b91c1c}}.kw.tracking{{background:var(--pill);color:var(--pillink)}}.kw.not{{background:var(--pill);color:var(--mute2)}}
.draftbadge{{font-size:9px;font-weight:700;background:var(--pill);color:var(--pillink);padding:1px 6px;border-radius:8px;margin-left:6px}}
.health{{display:flex;align-items:center;gap:8px;font-size:12px;font-weight:500;color:var(--mute);background:var(--card);border:1px solid var(--border);border-radius:12px;padding:12px 16px;margin-top:16px}}
.health b{{color:var(--ink)}}.health .dot{{width:7px;height:7px;border-radius:50%;background:var(--teal)}}
.foot{{font-size:11px;color:var(--mute);margin-top:26px;display:flex;gap:6px;flex-wrap:wrap}}
.chip{{padding:3px 9px;border-radius:20px;font-size:10px;font-weight:700}}.chip.on{{background:#e7f8ee;color:#15803d}}.chip.off{{background:var(--pill);color:var(--pillink)}}
.hidden{{display:none}}
.kpis{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:4px 0 20px}}
.kpi{{display:flex;align-items:baseline;gap:12px;padding:14px 16px;background:var(--pill);border-radius:12px}}
.gk-big{{font-size:30px;font-weight:800;letter-spacing:-1px;color:var(--accent);line-height:1}}
.gk-lbl{{font-size:12px;font-weight:700;line-height:1.35}}.gk-lbl .muted{{font-weight:500}}
tr.geo-b.us td{{background:rgba(123,47,190,.07);font-weight:800}}
.kw-toggle{{margin-top:18px;border-top:1px solid var(--border);padding-top:14px}}
.kw-toggle summary{{cursor:pointer;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--mute);list-style:none;display:flex;align-items:center;gap:8px}}
.kw-toggle summary::-webkit-details-marker{{display:none}}
.kw-toggle summary::before{{content:'▸';color:var(--accent)}}
.kw-toggle[open] summary::before{{content:'▾'}}
.kw-toggle summary:hover{{color:var(--ink)}}
.kw-toggle table{{margin-top:12px}}
</style></head><body>
<div class="header">
  <div class="brand"><svg width="24" height="24" viewBox="0 0 24 24"><circle cx="12" cy="12" r="11" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="6.3" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="2" fill="currentColor"/></svg>
    <span class="t">Allium</span><span class="bar">|</span><span class="t" style="font-weight:700">Marketing Funnel</span></div>
  <div class="hr"><span class="email">alex.nin@allium.so</span>
    <div class="tog"><button id="lt" class="active" onclick="setTheme('light')">☀</button><button id="dt" onclick="setTheme('dark')">☾</button></div></div>
</div>
<div class="wrap">
  <div class="banner">Reach → traffic → conversion → content · updated {esc(s['generated_at'])}<br>{notes}</div>
  <div class="tabs"><button id="tab-exec" class="active" onclick="setTab('exec')">Exec</button><button id="tab-ops" onclick="setTab('ops')">Content ops</button></div>

  <div id="exec-view">
    <div class="heroes">{traffic_card}{conv_card}</div>

    <div class="card">
      <div class="card-head"><div><div class="sec">TRENDS OVER TIME</div><div class="sub">Conversion funnel + reach (impressions)</div></div>
        <div class="tog2"><button id="bw" onclick="setGran('week')">Weekly</button><button id="bm" class="active" onclick="setGran('month')">Monthly</button></div></div>
      <div class="chart-lbl">Conversion funnel — sessions ⊃ gate visits ⊃ submissions</div>
      <div class="legend"><span><i class="sw traf"></i>Sessions</span><span><i class="sw visit"></i>Gate visits</span><span><i class="sw sub"></i>Submissions</span></div>
      <div class="fbarsrow" id="funnel-bars"></div>
      <div class="chart-lbl">Reach — social impressions (X live · LinkedIn pending)</div>
      <div id="reach-chart"></div>
    </div>

    <div class="card"><div class="sec">REPORTS — WHAT TO DO</div>
      <div class="sub">promote = double down on social · fix = improve page copy (form's email-only) · working = leave it</div>
      <table><thead><tr><th>Report</th><th class="num">Subs</th><th class="num">Views</th><th class="num">Conv%</th><th>Action</th></tr></thead>
      <tbody>{report_action_rows(conv.get('reports', []))}</tbody></table></div>

    {seo_panel(s)}

    {geo_panel(s)}
  </div>

  <div id="ops-view" class="hidden">
    <div class="health"><span class="dot"></span><b>{n(content.get('ahrefs_keywords'))}</b> ranking keywords (Ahrefs) · engine learning signal</div>
    <div class="grid2" style="margin-top:16px">
      <div class="card"><div class="sec">TOP SOCIAL POSTS</div><div class="sub">X · impressions + engagement</div>
        <table><thead><tr><th>Post</th><th class="num">Impr</th><th class="num">Eng</th></tr></thead><tbody>{post_rows(reach['x'].get('top_posts', [])[:8])}</tbody></table></div>
      {striking_panel(s)}
    </div>
    {decay_panel(s)}
    <div class="grid2" style="margin-top:16px">{decay_section(s)}</div>
  </div>

  <div class="foot">Sources: {chips}</div>
</div>
<script>
if(localStorage.getItem('mf-theme')==='dark'){{document.body.classList.add('dark');document.getElementById('dt').classList.add('active');document.getElementById('lt').classList.remove('active');}}
function setTheme(t){{document.body.classList.toggle('dark',t==='dark');document.getElementById('dt').classList.toggle('active',t==='dark');document.getElementById('lt').classList.toggle('active',t==='light');localStorage.setItem('mf-theme',t);}}
function setTab(t){{document.getElementById('exec-view').classList.toggle('hidden',t!=='exec');document.getElementById('ops-view').classList.toggle('hidden',t!=='ops');document.getElementById('tab-exec').classList.toggle('active',t==='exec');document.getElementById('tab-ops').classList.toggle('active',t==='ops');}}
const FUNNEL={funnel}, REACH={reach_j}, SEO={seo_j}, CURRENT={current};
function seoLine(){{
  const rows=SEO||[], el=document.getElementById('seo-chart');
  if(!rows.length){{el.innerHTML='<p class="muted" style="font-size:12px">No search data yet.</p>';return;}}
  const W=1000,H=160,pad=34,max=Math.max(1,...rows.map(r=>r.page1));
  const sx=rows.length>1?(W-pad*2)/(rows.length-1):0, pt=(i,v)=>[pad+i*sx,H-pad-((v||0)/max*(H-pad*1.5))];
  const path=rows.map((r,i)=>{{const[x,y]=pt(i,r.page1);return(i?'L':'M')+x.toFixed(1)+' '+y.toFixed(1);}}).join(' ');
  const dots=rows.map((r,i)=>{{const[x,y]=pt(i,r.page1);return `<circle cx="${{x}}" cy="${{y}}" r="4" fill="var(--accent)"/><text x="${{x}}" y="${{y-9}}" text-anchor="middle" class="lc" style="fill:var(--accent)">${{r.page1.toLocaleString()}}</text><text x="${{x}}" y="${{H-10}}" text-anchor="middle" class="xl">${{r.k.slice(2)}}</text>`;}}).join('');
  el.innerHTML=`<svg width="100%" height="${{H}}" viewBox="0 0 ${{W}} ${{H}}" preserveAspectRatio="none"><path d="${{path}}" fill="none" stroke="var(--accent)" stroke-width="2.5"/>${{dots}}</svg>`;
}}
function funnelBars(g){{
  const rows=FUNNEL[g]||[], max=Math.max(1,...rows.map(r=>r.traffic)), H=170;
  const px=v=>Math.round((v||0)/max*H), seg=(h,c)=>`<div class="seg ${{c}}" style="height:${{Math.max(h,0)}}px"></div>`;
  document.getElementById('funnel-bars').innerHTML=rows.map(r=>{{
    const p=r.k===CURRENT[g]; let l=g==='month'?r.k.slice(2):r.k.replace(/^\\d{{4}}-/,''); if(p)l+=g==='month'?' MTD':' WTD';
    const s=px(r.traffic),v=px(r.visits),u=px(r.subs);
    return `<div class="fgroup"><div class="fvals"><span class="v-traf">${{r.traffic.toLocaleString()}}</span><span class="v-visit">${{r.visits.toLocaleString()}}</span><span class="v-sub">${{r.subs.toLocaleString()}}</span></div><div class="stackbar${{p?' partial':''}}" style="height:${{s}}px">${{seg(u,'sub')}}${{seg(v-u,'visit')}}${{seg(s-v,'traf')}}</div><div class="bar-lbl">${{l}}</div></div>`;
  }}).join('');
}}
function reachLine(g){{
  const rows=REACH[g]||[], el=document.getElementById('reach-chart');
  if(!rows.length){{el.innerHTML='<p class="muted" style="font-size:12px">No impression data yet.</p>';return;}}
  const W=1000,H=170,pad=34, max=Math.max(1,...rows.map(r=>r.x));
  const sx=rows.length>1?(W-pad*2)/(rows.length-1):0;
  const pt=(i,v)=>[pad+i*sx, H-pad-((v||0)/max*(H-pad*1.5))];
  const path=rows.map((r,i)=>{{const[x,y]=pt(i,r.x);return (i?'L':'M')+x.toFixed(1)+' '+y.toFixed(1);}}).join(' ');
  const dots=rows.map((r,i)=>{{const[x,y]=pt(i,r.x);const lb=g==='month'?r.k.slice(2):r.k.replace(/^\\d{{4}}-/,'');return `<circle cx="${{x}}" cy="${{y}}" r="4" fill="var(--teal)"/><text x="${{x}}" y="${{y-9}}" text-anchor="middle" class="lc">${{r.x.toLocaleString()}}</text><text x="${{x}}" y="${{H-10}}" text-anchor="middle" class="xl">${{lb}}</text>`;}}).join('');
  el.innerHTML=`<svg width="100%" height="${{H}}" viewBox="0 0 ${{W}} ${{H}}" preserveAspectRatio="none"><path d="${{path}}" fill="none" stroke="var(--teal)" stroke-width="2.5"/>${{dots}}</svg>`;
}}
function setGran(g){{document.getElementById('bw').classList.toggle('active',g==='week');document.getElementById('bm').classList.toggle('active',g==='month');funnelBars(g);reachLine(g);}}
setGran('month');seoLine();
</script></body></html>"""


if __name__ == "__main__":
    state = json.loads(config.STATE_PATH.read_text())
    out = config.FEEDBACK_DIR / "dashboard.html"
    out.write_text(render(state))
    print(f"dashboard -> {out}")
