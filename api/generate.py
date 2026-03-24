from http.server import BaseHTTPRequestHandler
import sys, os, json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "automation"))
import newsletter_generator as ng

MOCK_NARRATIVES = [
    {"rank": 1,
     "headline": "Base Surges Past Arbitrum in Daily Active Users",
     "lead": "Base recorded 850K daily active addresses on March 22 — a 34% jump in 14 days — overtaking Arbitrum for the first time.",
     "analysis": "Coinbase's aggressive onboarding campaign combined with USDC yield opportunities has driven sustained retail adoption. DAU on Base has grown 34% over 14 days, while Arbitrum has declined 8%. DEX volume on Base hit $2.1B over the period, suggesting transactional activity, not just bridging.",
     "chart": {"type": "line", "title": "Daily Active Users — L2 Comparison", "metric": "active_addresses",
               "series": [{"source": "chain", "name": "base"}, {"source": "chain", "name": "arbitrum"}],
               "y_label": "Active Addresses"}},
    {"rank": 2,
     "headline": "Stablecoin Flows Rotate Out of Ethereum Into Solana",
     "lead": "Solana stablecoin transfer volume hit $18B over 14 days — up 61% — while Ethereum's share fell from 54% to 41%.",
     "analysis": "The rotation is structural. Solana's near-zero fees and 400ms finality make it the preferred rail for high-frequency payments infrastructure. This data suggests the 'Ethereum as stablecoin settlement layer' thesis is being challenged at the margin.",
     "chart": {"type": "bar", "title": "Stablecoin Transfer Volume (14d)", "metric": "stablecoin_volume_usd",
               "series": [{"source": "chain", "name": "ethereum"}, {"source": "chain", "name": "solana"}],
               "y_label": "USD Volume"}},
    {"rank": 3,
     "headline": "DeFi Fee Revenue Compresses Across All Chains",
     "lead": "Total DeFi fee revenue dropped 22% across monitored chains over 14 days, with Ethereum falling hardest at -31%.",
     "analysis": "This isn't a demand signal — it's structural compression driven by intent-based routing. The divergence between volume and fees is the key signal: onchain activity is rising but fee extraction per dollar transacted is declining.",
     "chart": {"type": "line", "title": "DEX Fee Revenue Trend", "metric": "fees_usd",
               "series": [{"source": "chain", "name": "ethereum"}, {"source": "chain", "name": "base"},
                          {"source": "chain", "name": "solana"}],
               "y_label": "Fees (USD)"}},
]


def run(body):
    allium_key  = os.environ.get("ALLIUM_API_KEY", "")
    query_id    = os.environ.get("ALLIUM_QUERY_ID", "")
    anthropic_k = os.environ.get("ANTHROPIC_API_KEY", "")

    if not allium_key or not query_id:
        try:
            creds      = ng.load_credentials()
            allium_key = allium_key or creds.get("API_KEY", "")
            query_id   = query_id   or creds.get("QUERY_ID", "")
        except Exception:
            pass

    if not allium_key:
        raise ValueError("ALLIUM_API_KEY not configured")

    metrics_rows  = ng.run_sql(allium_key, query_id, ng.METRICS_SQL, "crosschain metrics")
    price_history = ng.fetch_price_history(allium_key)
    by_chain      = ng.pivot_by_chain(metrics_rows)

    if anthropic_k:
        data_summary = ng.build_data_summary(metrics_rows, price_history)
        try:
            narratives = ng.identify_narratives(data_summary, anthropic_k)
        except Exception:
            narratives = MOCK_NARRATIVES
    else:
        narratives = MOCK_NARRATIVES

    from datetime import datetime, timezone
    now      = datetime.now(timezone.utc)
    date_str = now.strftime("%B %d, %Y").upper()
    period   = f"{now.strftime('%b')} {now.day - 13}–{now.strftime('%b %d, %Y')}"

    narratives_with_charts = []
    charts_b64 = []
    for n in narratives:
        chart_b64 = ng.generate_chart(n, by_chain, price_history)
        narratives_with_charts.append((n, chart_b64))
        charts_b64.append(chart_b64)

    html = ng.build_email_html(narratives_with_charts, date_str, period)
    return {"narratives": narratives, "charts": charts_b64, "html": html, "date_str": date_str}


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body   = json.loads(self.rfile.read(length) or b"{}")
        try:
            result = run(body)
            self._respond(200, result)
        except Exception as e:
            self._respond(500, {"error": str(e)})

    def _respond(self, code, data):
        payload = json.dumps(data).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin",  "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")

    def log_message(self, *args):
        pass  # silence request logs
