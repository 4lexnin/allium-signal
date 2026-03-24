#!/usr/bin/env python3
"""
Allium Newsletter Generator — Narrative Edition
────────────────────────────────────────────────
Fetches 14 days of daily on-chain data from Allium, sends it to Claude
to identify the 3 most compelling market narratives, generates a supporting
chart for each, and renders a research-style newsletter.

Usage:
    python3 newsletter_generator.py [--dry-run] [--no-hubspot]

Required:
    ~/.allium/credentials  → API_KEY and QUERY_ID
    ANTHROPIC_API_KEY env  → Claude API key
    HUBSPOT_API_TOKEN env  → HubSpot private app token (optional)
"""

import os, sys, json, time, argparse, base64, io, re, textwrap
import urllib.request, urllib.error
from datetime import datetime, timezone

# ── Config ──────────────────────────────────────────────────────────────────

ALLIUM_BASE     = "https://api.allium.so"
HUBSPOT_BASE    = "https://api.hubapi.com"
ANTHROPIC_BASE  = "https://api.anthropic.com"
CREDENTIALS_FILE = os.path.expanduser("~/.allium/credentials")

# Chains to cover — must match values in crosschain.metrics.overview
CHAINS = ["ethereum", "base", "solana", "arbitrum", "polygon"]
CHAIN_LABELS = {
    "ethereum": "Ethereum", "base": "Base", "solana": "Solana",
    "arbitrum": "Arbitrum", "polygon": "Polygon",
}

# Price tokens (for 14-day history via developer API)
PRICE_TOKENS = [
    {"token_address": "0x0000000000000000000000000000000000000000", "chain": "ethereum", "symbol": "ETH"},
    {"token_address": "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf", "chain": "ethereum", "symbol": "BTC"},
    {"token_address": "So11111111111111111111111111111111111111112", "chain": "solana",   "symbol": "SOL"},
]

# Allium brand palette
# Primary: #7B2FBE (purple)  Dark bg: #0D0820  Lavender bg: #F3EEFF
CHAIN_COLORS = {
    "ethereum": "#7B2FBE",  # Allium primary purple
    "base":     "#A855F7",  # lighter purple
    "solana":   "#C084FC",  # lavender-purple
    "arbitrum": "#4ADE80",  # green accent (contrast)
    "polygon":  "#E879F9",  # fuchsia-purple
}
PRICE_COLORS = {"ETH": "#7B2FBE", "BTC": "#F7931A", "SOL": "#A855F7"}

# ── SQL ──────────────────────────────────────────────────────────────────────

METRICS_SQL = """
SELECT
  LOWER(CHAIN)                              AS chain,
  DATE(ACTIVITY_DATE)                       AS date,
  ROUND(NATIVE_TOKEN_PRICE_MEDIAN_USD, 2)   AS price_usd,
  ACTIVE_ADDRESSES,
  NEW_ADDRESSES,
  TOTAL_TRANSACTIONS                        AS transactions,
  ROUND(COALESCE(TRANSACTION_FEES_USD, 0), 0)         AS fees_usd,
  ROUND(COALESCE(DEX_VOLUME_USD, 0), 0)               AS dex_volume_usd,
  COALESCE(DEX_TRADER_COUNT, 0)                       AS dex_traders,
  ROUND(COALESCE(USD_STABLECOIN_TRANSFER_VOLUME_USD, 0), 0) AS stablecoin_volume_usd,
  ROUND(COALESCE(TVL_USD, 0), 0)                      AS tvl_usd
FROM crosschain.metrics.overview
WHERE LOWER(CHAIN) IN ('ethereum', 'base', 'solana', 'arbitrum', 'polygon')
  AND ACTIVITY_DATE >= CURRENT_DATE - 15
  AND ACTIVITY_DATE < CURRENT_DATE
ORDER BY date ASC, chain
"""

# ── Credentials & Allium API ─────────────────────────────────────────────────

def load_credentials():
    creds = {}
    if os.path.exists(CREDENTIALS_FILE):
        with open(CREDENTIALS_FILE) as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    creds[k.strip()] = v.strip()
    return creds.get("API_KEY"), creds.get("QUERY_ID")


def save_query_id(query_id):
    with open(CREDENTIALS_FILE, "a") as f:
        f.write(f"\nQUERY_ID={query_id}\n")
    print(f"  Saved QUERY_ID={query_id}")


def allium(method, path, api_key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        ALLIUM_BASE + path, data=data,
        headers={"Content-Type": "application/json", "X-API-KEY": api_key},
        method=method,
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Allium {method} {path} → {e.code}: {e.read().decode()}")


def ensure_query_id(api_key, query_id):
    if query_id:
        return query_id
    print("  Creating SQL template query...")
    resp = allium("POST", "/api/v1/explorer/queries", api_key,
                  {"title": "Newsletter Template", "config": {"sql": "{{ sql_query }}", "limit": 10000}})
    new_id = resp["query_id"]
    save_query_id(new_id)
    return new_id


def run_sql(api_key, query_id, sql, label):
    """Run SQL async, poll /query-runs/{run_id}, return rows."""
    print(f"  Querying: {label}...")
    resp = allium("POST", f"/api/v1/explorer/queries/{query_id}/run-async",
                  api_key, {"parameters": {"sql_query": sql}})
    run_id = resp["run_id"]

    for attempt in range(120):
        time.sleep(3)
        status_resp = allium("GET", f"/api/v1/explorer/query-runs/{run_id}", api_key)
        status = status_resp.get("status", "")
        if status == "success":
            results = allium("GET", f"/api/v1/explorer/query-runs/{run_id}/results", api_key)
            rows = results.get("data", []) if isinstance(results, dict) else results
            print(f"    ✓ {label}: {len(rows)} rows")
            return rows
        elif status == "failed":
            raise RuntimeError(f"Query '{label}' failed: {status_resp.get('error')}")
        if attempt % 5 == 0 and attempt > 0:
            print(f"    ... {label} ({status})")
    raise RuntimeError(f"Query '{label}' timed out")


def fetch_price_history(api_key):
    """Fetch 14-day daily OHLCV for ETH, BTC, SOL. Returns {symbol: [{date, open, close, high, low}]}."""
    print("  Fetching price history...")
    end_ts   = int(time.time())
    start_ts = end_ts - 15 * 86400
    results  = {}

    for token in PRICE_TOKENS:
        try:
            resp = allium("POST", "/api/v1/developer/prices/history", api_key, {
                "addresses": [{"token_address": token["token_address"], "chain": token["chain"]}],
                "start_timestamp": start_ts,
                "end_timestamp":   end_ts,
                "time_granularity": "1d",
            })
            # Response: {"items": [{"mint": ..., "prices": [{timestamp, price, open, close, ...}]}]}
            top_items = resp.get("items", []) if isinstance(resp, dict) else resp
            price_entries = top_items[0].get("prices", []) if top_items else []
            rows = []
            for entry in price_entries:
                ts = entry.get("timestamp", "")
                date = str(ts)[:10]  # "2026-03-10T..." → "2026-03-10"
                rows.append({
                    "date":  date,
                    "open":  entry.get("open",  entry.get("price", 0)),
                    "close": entry.get("close", entry.get("price", 0)),
                    "high":  entry.get("high",  entry.get("price", 0)),
                    "low":   entry.get("low",   entry.get("price", 0)),
                })
            results[token["symbol"]] = sorted(rows, key=lambda r: r["date"])
            time.sleep(1)
        except Exception as e:
            print(f"    Warning: price history for {token['symbol']} failed: {e}")
            results[token["symbol"]] = []

    return results


# ── Data Structuring ─────────────────────────────────────────────────────────

def pivot_by_chain(rows):
    """Convert flat rows into {chain: {date: {metric: value}}}."""
    by_chain = {}
    for row in rows:
        chain = row.get("chain", "").lower()
        date  = str(row.get("date", ""))[:10]
        if chain not in by_chain:
            by_chain[chain] = {}
        by_chain[chain][date] = row
    return by_chain


def build_data_summary(metrics_rows, price_history):
    """Format all data into a readable text block for Claude."""
    by_chain = pivot_by_chain(metrics_rows)
    dates    = sorted({str(r.get("date", ""))[:10] for r in metrics_rows})

    def fmt(n, prefix="", suffix=""):
        if n is None or n == 0:
            return "N/A"
        try:
            n = float(n)
            if n >= 1e9:
                return f"{prefix}{n/1e9:.2f}B{suffix}"
            elif n >= 1e6:
                return f"{prefix}{n/1e6:.1f}M{suffix}"
            elif n >= 1e3:
                return f"{prefix}{n/1e3:.1f}K{suffix}"
            return f"{prefix}{n:.2f}{suffix}"
        except Exception:
            return str(n)

    lines = ["=" * 70]
    lines.append("ON-CHAIN METRICS — LAST 14 DAYS (daily)")
    lines.append("=" * 70)
    lines.append("")

    for chain in CHAINS:
        if chain not in by_chain:
            continue
        label  = CHAIN_LABELS.get(chain, chain)
        data   = by_chain[chain]
        sorted_dates = sorted(data.keys())
        if not sorted_dates:
            continue

        lines.append(f"── {label} ──")
        lines.append(f"{'Date':<12} {'DAU':>10} {'Txns':>12} {'Fees(USD)':>12} {'DEX Vol':>12} {'Stables':>12} {'TVL':>12}")
        lines.append("-" * 75)

        for d in sorted_dates[-14:]:
            r = data[d]
            lines.append(
                f"{d:<12} "
                f"{fmt(r.get('active_addresses')):>10} "
                f"{fmt(r.get('transactions')):>12} "
                f"{fmt(r.get('fees_usd'), '$'):>12} "
                f"{fmt(r.get('dex_volume_usd'), '$'):>12} "
                f"{fmt(r.get('stablecoin_volume_usd'), '$'):>12} "
                f"{fmt(r.get('tvl_usd'), '$'):>12}"
            )

        # 14d summary
        vals = list(data.values())
        first, last = vals[0], vals[-1]
        def pct(a, b, key):
            va, vb = float(a.get(key) or 0), float(b.get(key) or 0)
            if va == 0:
                return "N/A"
            return f"{((vb-va)/va*100):+.1f}%"

        lines.append(f"  14d change → DAU: {pct(first,last,'active_addresses')}  "
                     f"DEX Vol: {pct(first,last,'dex_volume_usd')}  "
                     f"Stables: {pct(first,last,'stablecoin_volume_usd')}  "
                     f"TVL: {pct(first,last,'tvl_usd')}")
        lines.append("")

    # Price section
    lines.append("── Token Prices (14-day daily close) ──")
    for sym, rows in price_history.items():
        if not rows:
            continue
        prices = [r["close"] for r in rows if r.get("close")]
        if len(prices) >= 2:
            chg = (prices[-1] - prices[0]) / prices[0] * 100
            lines.append(
                f"  {sym}: ${prices[-1]:,.0f} now  |  "
                f"${prices[0]:,.0f} 14d ago  |  "
                f"{chg:+.1f}% over period  |  "
                f"range ${min(prices):,.0f}–${max(prices):,.0f}"
            )
    lines.append("")

    return "\n".join(lines)


# ── Claude: Narrative Identification ─────────────────────────────────────────

ANALYST_PROMPT = """\
You are a senior blockchain data analyst writing the editorial for Allium's bi-weekly newsletter.

Audience: a mix of crypto-native analysts and institutional investors.
They want insight, not description. They know what TVL is. Give them the "so what."

TASK: Review the 14 days of on-chain data below. Identify the 3 most compelling narratives.

A good narrative:
- Has a clear trend, anomaly, or structural shift in the data
- Explains *why* it matters (market structure, user behavior, capital flows)
- Is supported by specific numbers from the data
- Is NOT just "X went up" — it has a thesis

For each narrative, also specify the best chart to illustrate it.
Available metrics for charts: active_addresses, transactions, fees_usd, dex_volume_usd,
stablecoin_volume_usd, tvl_usd, price_usd
Available chains: Ethereum, Base, Solana, Arbitrum, Polygon
Available price symbols: ETH, BTC, SOL

Return ONLY valid JSON — no markdown, no commentary before or after:

{
  "narratives": [
    {
      "rank": 1,
      "headline": "Punchy headline, max 10 words, no colons or em dashes",
      "lead": "2–3 sentences. State the trend, why it matters, who should care.",
      "analysis": "2–3 sentences. Back it up with specific numbers from the data.",
      "chart": {
        "type": "line",
        "title": "Chart title (short)",
        "metric": "dex_volume_usd",
        "series": [
          {"source": "chain", "name": "Base"},
          {"source": "chain", "name": "Ethereum"}
        ],
        "y_label": "DEX Volume (USD)"
      }
    }
  ]
}

Note on chart.series: use source="chain" + name=ChainName for on-chain metrics,
or source="price" + name=Symbol for token prices.

---

DATA:

{data}
"""

def identify_narratives(data_summary, anthropic_key):
    """Call Claude to identify 3 narratives + chart specs. Returns list of dicts."""
    prompt = ANALYST_PROMPT.replace("{data}", data_summary)

    body = {
        "model": "claude-sonnet-4-6",
        "max_tokens": 2000,
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        ANTHROPIC_BASE + "/v1/messages",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "x-api-key": anthropic_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        result = json.loads(resp.read())

    text = result["content"][0]["text"].strip()

    # Strip any markdown code fences if present
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    parsed = json.loads(text)
    return parsed.get("narratives", [])


# ── Chart Generation ─────────────────────────────────────────────────────────

def _check_matplotlib():
    try:
        import matplotlib
        return True
    except ImportError:
        return False


def generate_chart(narrative, by_chain, price_history):
    """
    Generate a PNG chart for one narrative.
    Returns base64-encoded PNG string, or None on failure.
    """
    if not _check_matplotlib():
        print("    Warning: matplotlib not installed — skipping charts")
        print("    Run: pip install matplotlib")
        return None

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    from matplotlib.ticker import FuncFormatter

    chart_spec = narrative.get("chart", {})
    chart_type = chart_spec.get("type", "line")
    metric     = chart_spec.get("metric", "dex_volume_usd")
    series     = chart_spec.get("series", [])
    title      = chart_spec.get("title", narrative.get("headline", ""))
    y_label    = chart_spec.get("y_label", "")

    # ── Collect series data ──
    plot_data = []
    for s in series:
        src  = s.get("source", "chain")
        name = s.get("name", "")

        if src == "price":
            rows = price_history.get(name, [])
            if not rows:
                continue
            xs = [r["date"] for r in rows]
            ys = [r.get("close", 0) for r in rows]
            color = PRICE_COLORS.get(name, "#888")
        else:  # chain
            chain_key = name.lower()
            chain_data = by_chain.get(chain_key, {})
            if not chain_data:
                continue
            xs = sorted(chain_data.keys())
            ys = [float(chain_data[d].get(metric) or 0) for d in xs]
            color = CHAIN_COLORS.get(chain_key, "#888")

        if any(y > 0 for y in ys):
            plot_data.append({"name": name, "xs": xs, "ys": ys, "color": color})

    if not plot_data:
        print(f"    Warning: no data for chart '{title}'")
        return None

    # ── Plot ──
    fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=130)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#FDFBFF")   # very light lavender tint

    # Determine if values are USD
    is_usd = any(k in y_label.lower() or k in metric for k in ("usd", "volume", "fees", "tvl", "price"))

    def usd_fmt(x, _):
        if x >= 1e9:
            return f"${x/1e9:.1f}B"
        if x >= 1e6:
            return f"${x/1e6:.0f}M"
        if x >= 1e3:
            return f"${x/1e3:.0f}K"
        return f"${x:,.0f}"

    def addr_fmt(x, _):
        if x >= 1e6:
            return f"{x/1e6:.1f}M"
        if x >= 1e3:
            return f"{x/1e3:.0f}K"
        return f"{x:,.0f}"

    formatter = usd_fmt if is_usd else addr_fmt

    if chart_type == "bar" and len(plot_data) > 0:
        import numpy as np
        dates = plot_data[0]["xs"][-14:]
        x = np.arange(len(dates))
        w = 0.8 / max(len(plot_data), 1)
        for i, s in enumerate(plot_data):
            vals = s["ys"][-14:]
            ax.bar(x + i * w - 0.4 + w / 2, vals, w, label=s["name"], color=s["color"], alpha=0.85)
        ax.set_xticks(x[::2])
        ax.set_xticklabels([d[5:] for d in dates[::2]], fontsize=8, rotation=30, ha="right")
    else:
        for s in plot_data:
            xs_dt = [datetime.strptime(d, "%Y-%m-%d") for d in s["xs"][-14:]]
            ys    = s["ys"][-14:]
            ax.plot(xs_dt, ys, linewidth=2, color=s["color"], label=s["name"], marker="o",
                    markersize=3, solid_capstyle="round")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
        ax.xaxis.set_major_locator(mdates.DayLocator(interval=3))
        fig.autofmt_xdate(rotation=30, ha="right")

    ax.yaxis.set_major_formatter(FuncFormatter(formatter))
    ax.set_title(title, fontsize=11, fontweight="bold", color="#111111", pad=10)
    ax.set_ylabel(y_label, fontsize=9, color="#6b7280")
    ax.tick_params(labelsize=8, colors="#6b7280")
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#E9D5FF")   # Allium lavender border
    ax.grid(axis="y", color="#F3EEFF", linewidth=0.8, linestyle="-")  # lavender grid
    ax.set_axisbelow(True)

    if len(plot_data) > 1:
        ax.legend(fontsize=8, framealpha=0, loc="upper left")

    plt.tight_layout(pad=1.2)

    buf = io.BytesIO()
    plt.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode()


# ── Email Template ────────────────────────────────────────────────────────────

def build_email_html(narratives_with_charts, date_str, period_label):
    """Render narrative-first email HTML."""

    # SVG Allium logo — concentric circles matching brand mark
    def allium_logo_svg(color="#111111", size=26):
        s = size
        cx = s / 2
        stroke = s * 0.072      # stroke width scales with size
        r1 = cx - stroke / 2    # outer ring inner edge
        r2 = r1 * 0.68
        r3 = r1 * 0.36
        return (
            f'<svg width="{s}" height="{s}" viewBox="0 0 {s} {s}" '
            f'fill="none" xmlns="http://www.w3.org/2000/svg" '
            f'style="display:inline-block;vertical-align:middle;margin-right:7px;">'
            f'<circle cx="{cx}" cy="{cx}" r="{r1:.2f}" stroke="{color}" stroke-width="{stroke:.2f}"/>'
            f'<circle cx="{cx}" cy="{cx}" r="{r2:.2f}" stroke="{color}" stroke-width="{stroke:.2f}"/>'
            f'<circle cx="{cx}" cy="{cx}" r="{r3:.2f}" stroke="{color}" stroke-width="{stroke:.2f}"/>'
            f'<circle cx="{cx}" cy="{cx}" r="{stroke:.2f}" fill="{color}"/>'
            f'</svg>'
        )

    # Build narrative sections
    narrative_sections = ""
    for i, (n, chart_b64) in enumerate(narratives_with_charts, 1):
        rank_label = ["Signal 01", "Signal 02", "Signal 03"][min(i - 1, 2)]

        chart_html = ""
        if chart_b64:
            chart_html = f"""
            <div style="margin:20px 0 4px;">
              <img src="data:image/png;base64,{chart_b64}"
                   alt="{n.get('chart', {}).get('title', 'Chart')}"
                   width="100%" style="max-width:100%;border-radius:8px;display:block;
                                       border:1px solid #EDE8E8;">
              <div style="font-size:11px;color:#9c8f8f;margin-top:7px;text-align:center;
                           letter-spacing:.02em;">
                {n.get('chart', {}).get('title', '')}
              </div>
            </div>"""
        else:
            chart_html = "<p style='color:#9c8f8f;font-size:13px;font-style:italic;'>[Chart unavailable]</p>"

        # Purple accent for all three (Allium primary)
        border_color = "#7B2FBE"

        narrative_sections += f"""
        <!-- Narrative {i} -->
        <tr><td style="padding:28px 0 0;">
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td style="border-top:2px solid #E8E0F0;padding-top:24px;">
                <!-- Signal label with dotted drop shadow -->
                <div style="display:inline-block;position:relative;
                            padding-right:2px;padding-bottom:2px;margin-bottom:14px;">
                  <!-- Dotted shadow layer -->
                  <div style="position:absolute;right:0;bottom:0;
                              width:calc(100% - 1px);height:calc(100% - 1px);
                              background-image:radial-gradient(circle,#999999 0.4px,transparent 0.4px);
                              background-size:2.5px 2.5px;border-radius:10px;"></div>
                  <!-- Badge -->
                  <div style="position:relative;background:#CE51C5;
                              border:1px solid #8B1B84;color:#ffffff;
                              font-size:10px;font-weight:700;letter-spacing:.14em;
                              text-transform:uppercase;padding:9px 18px;border-radius:10px;">
                    {rank_label}
                  </div>
                </div>
                <!-- Headline -->
                <h2 style="font-size:20px;font-weight:800;color:#111111;margin:0 0 14px;
                           line-height:1.3;font-family:'Manrope',-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
                  {n.get('headline', '')}
                </h2>
                <!-- Lead -->
                <p style="font-size:15px;line-height:1.8;color:#2a2a2a;margin:0 0 20px;
                          font-family:'Manrope',-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
                  {n.get('lead', '')}
                </p>
                <!-- Chart -->
                {chart_html}
                <!-- Analysis callout -->
                <table width="100%" cellpadding="0" cellspacing="0" style="margin-top:18px;">
                  <tr>
                    <td style="border-left:3px solid {border_color};padding:12px 16px;
                               background:#FAF7FD;border-radius:0 6px 6px 0;">
                      <p style="font-size:13.5px;line-height:1.75;color:#4a4a4a;margin:0;
                                font-family:'Manrope',-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
                        {n.get('analysis', '')}
                      </p>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>
        </td></tr>"""

    logo_dark  = allium_logo_svg("#111111", 26)
    logo_light = allium_logo_svg("#ffffff", 28)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>The Allium Signal | {date_str}</title>
  <link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    body, table, td, p, h2, div, span, a {{
      font-family: 'Manrope', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif !important;
    }}
  </style>
</head>
<body style="margin:0;padding:0;background:#F1EDED;
             font-family:'Manrope',-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">

<!-- Outer page bg -->
<table width="100%" cellpadding="0" cellspacing="0"
       style="background:#F1EDED;min-height:100vh;">
  <tr><td align="center" style="padding:40px 16px 48px;">

    <!-- Card wrapper — white rounded card like allium.so -->
    <table width="640" cellpadding="0" cellspacing="0"
           style="max-width:640px;width:100%;
                  background:#ffffff;
                  border-radius:16px;
                  box-shadow:0 2px 24px rgba(0,0,0,0.08),0 0 0 1px rgba(0,0,0,0.04);">

      <!-- ── HEADER ── -->
      <tr>
        <td style="background:#ffffff;border-radius:16px 16px 0 0;padding:44px 44px 40px;">

          <!-- Eyebrow badge -->
          <div style="display:inline-block;
                      background:#DFACE0;
                      border:1px solid #B26BB2;
                      color:#1a1a2e;
                      font-size:10px;font-weight:700;letter-spacing:.16em;
                      text-transform:uppercase;padding:10px 20px;border-radius:12px;
                      margin-bottom:24px;">
            Intelligence &nbsp;·&nbsp; {date_str}
          </div>

          <!-- Title -->
          <div style="color:#0D0820;font-size:34px;font-weight:800;line-height:1.15;
                      margin-bottom:12px;letter-spacing:-.3px;">
            The Allium Signal
          </div>

          <!-- Subtitle -->
          <div style="color:#555060;font-size:14px;line-height:1.65;">
            Turning 14 days of onchain data into 3 signals that matter.
          </div>
        </td>
      </tr>

      <!-- ── BODY ── -->
      <tr>
        <td style="background:#ffffff;padding:8px 44px 40px;border-radius:0;">
          <table width="100%" cellpadding="0" cellspacing="0">
            {narrative_sections}
          </table>
        </td>
      </tr>

      <!-- ── FOOTER ── -->
      <tr>
        <td style="background:#DFACE0;border-radius:0 0 16px 16px;padding:32px 44px 28px;">

          <!-- Logo -->
          <div style="margin-bottom:12px;line-height:1;">
            {logo_dark}
            <span style="font-size:16px;font-weight:800;color:#111111;
                         vertical-align:middle;letter-spacing:-.2px;">Allium</span>
          </div>

          <!-- Tagline -->
          <div style="color:#3a2a3a;font-size:13px;line-height:1.7;margin-bottom:4px;">
            The system of record for onchain finance.
          </div>
          <div style="color:#6a5a6a;font-size:12px;line-height:1.7;margin-bottom:20px;">
            150+ blockchains &nbsp;·&nbsp; Enterprise-grade &nbsp;·&nbsp; Real-time &amp; historical data
          </div>

          <!-- Divider -->
          <div style="border-top:1px solid rgba(0,0,0,0.1);margin-bottom:18px;"></div>

          <!-- Links -->
          <div>
            <a href="https://www.allium.so"
               style="color:#7B2FBE;font-size:12px;font-weight:600;text-decoration:none;">
              allium.so
            </a>
            <span style="color:#9a8a9a;font-size:12px;">&nbsp;&nbsp;·&nbsp;&nbsp;</span>
            <a href="{{{{unsubscribe_link}}}}"
               style="color:#7a6a7a;font-size:12px;text-decoration:none;">Unsubscribe</a>
          </div>

          <div style="color:#9a8a9a;font-size:11px;margin-top:12px;">Powered by Allium</div>
        </td>
      </tr>

    </table><!-- /card -->

  </td></tr>
</table><!-- /page -->

</body>
</html>"""


# ── HubSpot ───────────────────────────────────────────────────────────────────

def get_portal_id(token):
    req = urllib.request.Request(
        HUBSPOT_BASE + "/account-info/v3/details",
        headers={"Authorization": f"Bearer {token}"}, method="GET",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read()).get("portalId")
    except Exception:
        return None


def create_hubspot_draft(token, name, subject, html):
    body = {
        "name": name,
        "subject": subject,
        "content": {"html": html},
        "settings": {"contentTypeCategory": "BATCH_EMAIL"},
    }
    req = urllib.request.Request(
        HUBSPOT_BASE + "/marketing/v3/emails",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            data     = json.loads(resp.read())
            draft_id = data.get("id")
            pid      = get_portal_id(token)
            edit_url = f"https://app.hubspot.com/email/{pid}/edit/{draft_id}" if draft_id and pid else None
            return draft_id, edit_url
    except urllib.error.HTTPError as e:
        print(f"  HubSpot error ({e.code}): {e.read().decode()[:300]}")
        return None, None


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run",    action="store_true")
    parser.add_argument("--no-hubspot", action="store_true")
    args = parser.parse_args()

    now      = datetime.now(timezone.utc)
    date_str = now.strftime("%B %d, %Y")
    slug     = now.strftime("%Y-%m-%d")
    period   = f"Bi-Weekly Edition · {now.strftime('%b %d, %Y')}"

    print(f"\n{'='*60}")
    print(f"  Allium Newsletter Generator — Narrative Edition")
    print(f"  {date_str}")
    print(f"{'='*60}\n")

    # ── 1. Credentials ──
    print("[ 1/5 ] Credentials...")
    api_key, query_id = load_credentials()
    if not api_key:
        print("ERROR: No API key in ~/.allium/credentials")
        sys.exit(1)
    query_id = ensure_query_id(api_key, query_id)
    print(f"  ✓ key loaded, query_id={query_id}\n")

    # ── 2. Fetch data ──
    print("[ 2/5 ] Fetching 14-day metrics from Allium...")
    metrics_rows  = []
    price_history = {}

    try:
        metrics_rows = run_sql(api_key, query_id, METRICS_SQL, "crosschain metrics (14d)")
    except Exception as e:
        print(f"  Warning: metrics query failed: {e}")

    try:
        time.sleep(1)
        price_history = fetch_price_history(api_key)
    except Exception as e:
        print(f"  Warning: price history failed: {e}")

    if not metrics_rows and not price_history:
        print("  ERROR: No data fetched. Check API key and credentials.")
        sys.exit(1)

    print()

    # ── 3. Analyst pass ──
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not anthropic_key:
        print("[ 3/5 ] ANTHROPIC_API_KEY not set — skipping narrative analysis.\n")
        narratives = []
    else:
        print("[ 3/5 ] Sending data to Claude for narrative analysis...")
        by_chain     = pivot_by_chain(metrics_rows)
        data_summary = build_data_summary(metrics_rows, price_history)

        # Save data summary for debugging
        summary_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    f"data_summary_{slug}.txt")
        with open(summary_path, "w") as f:
            f.write(data_summary)
        print(f"  Data summary saved to {os.path.basename(summary_path)}")

        try:
            narratives = identify_narratives(data_summary, anthropic_key)
            print(f"  ✓ {len(narratives)} narratives identified:")
            for n in narratives:
                print(f"    {n['rank']}. {n['headline']}")
        except Exception as e:
            print(f"  Warning: narrative identification failed: {e}")
            narratives = []
        print()

    # ── 4. Generate charts ──
    print("[ 4/5 ] Generating charts...")
    by_chain = pivot_by_chain(metrics_rows)
    narratives_with_charts = []

    for n in narratives:
        try:
            chart_b64 = generate_chart(n, by_chain, price_history)
            narratives_with_charts.append((n, chart_b64))
            status = "✓" if chart_b64 else "⚠ no chart"
            print(f"  {status} Chart for: {n.get('headline','')[:50]}")
        except Exception as e:
            print(f"  Warning: chart generation failed for '{n.get('headline','')}': {e}")
            narratives_with_charts.append((n, None))

    if not narratives_with_charts:
        print("  No narratives — using mock data for design preview.")
        mock_narratives = [
            {"rank": 1, "headline": "Base Surges Past Arbitrum in Daily Active Users",
             "lead": "Base recorded 850K daily active addresses on March 22 — a 34% jump in 14 days — overtaking Arbitrum for the first time.",
             "analysis": "Coinbase's aggressive onboarding campaign combined with USDC yield opportunities has driven sustained retail adoption. DAU on Base has grown 34% over 14 days, while Arbitrum has declined 8%. DEX volume on Base hit $2.1B over the period, suggesting this is transactional activity, not just bridging. Worth watching: if Base fee revenue continues to rise, it signals a structurally different L2 dynamic than the gas-fee race to zero.",
             "chart": {"type": "line", "title": "Daily Active Users — L2 Comparison", "metric": "active_addresses", "series": [{"source": "chain", "name": "base"}, {"source": "chain", "name": "arbitrum"}], "y_label": "Active Addresses"}},
            {"rank": 2, "headline": "Stablecoin Flows Rotate Out of Ethereum Into Solana",
             "lead": "Solana stablecoin transfer volume hit $18B over 14 days — up 61% — while Ethereum's share fell from 54% to 41% of cross-chain stablecoin flows.",
             "analysis": "The rotation is structural. Solana's near-zero fees and 400ms finality make it the preferred rail for high-frequency payments infrastructure. Three stablecoin issuers launched native Solana programs in the past 30 days. This data suggests the 'Ethereum as stablecoin settlement layer' thesis is being challenged at the margin — not by retail, but by payments builders optimizing for throughput.",
             "chart": {"type": "bar", "title": "Stablecoin Transfer Volume (14d)", "metric": "stablecoin_volume_usd", "series": [{"source": "chain", "name": "ethereum"}, {"source": "chain", "name": "solana"}], "y_label": "USD Volume"}},
            {"rank": 3, "headline": "DeFi Fee Revenue Compresses Across All Chains",
             "lead": "Total DeFi fee revenue dropped 22% across monitored chains over 14 days, with Ethereum falling hardest at -31%.",
             "analysis": "This isn't a demand signal — it's a structural compression driven by intent-based routing and aggregator optimization. As meta-aggregators route flow to the cheapest execution path, protocol fee capture narrows. For Ethereum validators and LPs, this is a margin squeeze, not a volume squeeze — DEX volume was flat. The divergence between volume and fees is the key signal: onchain activity is rising but fee extraction per dollar transacted is declining.",
             "chart": {"type": "line", "title": "DEX Fee Revenue Trend", "metric": "fees_usd", "series": [{"source": "chain", "name": "ethereum"}, {"source": "chain", "name": "base"}, {"source": "chain", "name": "solana"}], "y_label": "Fees (USD)"}},
        ]
        for n in mock_narratives:
            try:
                chart_b64 = generate_chart(n, by_chain, price_history)
                narratives_with_charts.append((n, chart_b64))
                print(f"  ✓ Mock chart: {n['headline'][:50]}")
            except Exception as e:
                print(f"  ⚠ Mock chart failed: {e}")
                narratives_with_charts.append((n, None))

    print()

    # ── 5. Build & save HTML ──
    print("[ 5/5 ] Building newsletter HTML...")
    html = build_email_html(narratives_with_charts, date_str, period)

    out_dir  = os.path.dirname(os.path.abspath(__file__))
    out_path = os.path.join(out_dir, f"newsletter_{slug}.html")
    with open(out_path, "w") as f:
        f.write(html)
    print(f"  ✓ Saved to {out_path}")

    if args.dry_run or args.no_hubspot:
        print(f"\n✅ Done. Preview: open '{out_path}'\n")
        return

    hs_token = os.environ.get("HUBSPOT_API_TOKEN", "")
    if not hs_token:
        print("\n  HUBSPOT_API_TOKEN not set — skipping HubSpot.")
        print(f"\n✅ Done. Preview: open '{out_path}'\n")
        return

    print("\n  Uploading draft to HubSpot...")
    draft_id, edit_url = create_hubspot_draft(
        hs_token,
        f"Allium Data Digest — {date_str}",
        f"🔵 Allium Data Digest | {date_str}",
        html,
    )
    if edit_url:
        print(f"  ✓ Draft: {edit_url}")
    elif draft_id:
        print(f"  ✓ Draft created (ID: {draft_id})")
    else:
        print("  HubSpot upload failed — HTML saved locally.")

    print(f"\n✅ Done. Preview: open '{out_path}'\n")
    print("Powered by Allium")


if __name__ == "__main__":
    main()
