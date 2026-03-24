import sys, os, traceback

API_DIR  = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(API_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "automation"))
sys.path.insert(0, ROOT_DIR)

from flask import Flask, request, jsonify, Response, render_template

# Try importing newsletter_generator — capture any error so the app still starts
try:
    import newsletter_generator as ng
    NG_ERROR = None
except Exception as e:
    ng = None
    NG_ERROR = traceback.format_exc()

app = Flask(__name__, template_folder="templates")

MOCK_NARRATIVES = [
    {"rank": 1,
     "headline": "Base Surges Past Arbitrum in Daily Active Users",
     "lead": "Base recorded 850K daily active addresses — a 34% jump in 14 days — overtaking Arbitrum for the first time.",
     "analysis": "Coinbase's aggressive onboarding campaign combined with USDC yield opportunities has driven sustained retail adoption. DAU on Base has grown 34% over 14 days, while Arbitrum has declined 8%. DEX volume on Base hit $2.1B, suggesting transactional activity, not just bridging.",
     "chart": {"type": "line", "title": "Daily Active Users — L2 Comparison", "metric": "active_addresses",
               "series": [{"source": "chain", "name": "base"}, {"source": "chain", "name": "arbitrum"}],
               "y_label": "Active Addresses"}},
    {"rank": 2,
     "headline": "Stablecoin Flows Rotate Out of Ethereum Into Solana",
     "lead": "Solana stablecoin transfer volume hit $18B over 14 days — up 61% — while Ethereum's share fell from 54% to 41%.",
     "analysis": "The rotation is structural. Solana's near-zero fees and 400ms finality make it the preferred rail for payments infrastructure.",
     "chart": {"type": "bar", "title": "Stablecoin Transfer Volume (14d)", "metric": "stablecoin_volume_usd",
               "series": [{"source": "chain", "name": "ethereum"}, {"source": "chain", "name": "solana"}],
               "y_label": "USD Volume"}},
    {"rank": 3,
     "headline": "DeFi Fee Revenue Compresses Across All Chains",
     "lead": "Total DeFi fee revenue dropped 22% across monitored chains over 14 days, with Ethereum falling hardest at -31%.",
     "analysis": "Structural compression driven by intent-based routing. Volume is flat but fee extraction per dollar transacted is declining.",
     "chart": {"type": "line", "title": "DEX Fee Revenue Trend", "metric": "fees_usd",
               "series": [{"source": "chain", "name": "ethereum"}, {"source": "chain", "name": "base"},
                          {"source": "chain", "name": "solana"}],
               "y_label": "Fees (USD)"}},
]


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/debug")
def debug():
    html_path = os.path.join(ROOT_DIR, "public", "index.html")
    ng_path   = os.path.join(ROOT_DIR, "automation", "newsletter_generator.py")
    return jsonify({
        "api_dir":       API_DIR,
        "root_dir":      ROOT_DIR,
        "cwd":           os.getcwd(),
        "index_exists":  os.path.exists(html_path),
        "ng_exists":     os.path.exists(ng_path),
        "ng_error":      NG_ERROR,
        "sys_path":      sys.path[:6],
        "env_keys":      [k for k in os.environ if "ALLIUM" in k or "ANTHROPIC" in k or "HUBSPOT" in k],
    })


@app.route("/api/generate", methods=["POST", "OPTIONS"])
def generate():
    if request.method == "OPTIONS":
        return _cors(jsonify({}))
    if NG_ERROR:
        return _cors(jsonify({"error": f"newsletter_generator failed to load: {NG_ERROR}"}), 500)
    try:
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
            return _cors(jsonify({"error": "ALLIUM_API_KEY not configured"}), 500)

        metrics_rows  = ng.run_sql(allium_key, query_id, ng.METRICS_SQL, "crosschain metrics")
        price_history = ng.fetch_price_history(allium_key)
        by_chain      = ng.pivot_by_chain(metrics_rows)

        narratives = MOCK_NARRATIVES
        if anthropic_k:
            try:
                narratives = ng.identify_narratives(ng.build_data_summary(metrics_rows, price_history), anthropic_k)
            except Exception:
                pass

        from datetime import datetime, timezone
        now      = datetime.now(timezone.utc)
        date_str = now.strftime("%B %d, %Y").upper()
        period   = f"{now.strftime('%b')} {now.day - 13}–{now.strftime('%b %d, %Y')}"

        narratives_with_charts, charts_b64 = [], []
        for n in narratives:
            chart_b64 = ng.generate_chart(n, by_chain, price_history)
            narratives_with_charts.append((n, chart_b64))
            charts_b64.append(chart_b64)

        html = ng.build_email_html(narratives_with_charts, date_str, period)
        return _cors(jsonify({"narratives": narratives, "charts": charts_b64, "html": html, "date_str": date_str}))

    except Exception as e:
        return _cors(jsonify({"error": str(e), "trace": traceback.format_exc()}), 500)


@app.route("/api/push", methods=["POST", "OPTIONS"])
def push():
    if request.method == "OPTIONS":
        return _cors(jsonify({}))
    try:
        data         = request.get_json(force=True) or {}
        expected_pin = os.environ.get("HUBSPOT_PUSH_PIN", "")
        if not expected_pin or data.get("pin", "") != expected_pin:
            return _cors(jsonify({"error": "Invalid PIN"}), 403)
        hubspot_token = os.environ.get("HUBSPOT_API_TOKEN", "")
        if not hubspot_token:
            return _cors(jsonify({"error": "HUBSPOT_API_TOKEN not configured"}), 500)
        html     = data.get("html", "")
        date_str = data.get("date_str", "")
        subject  = f"The Allium Signal — {date_str}" if date_str else "The Allium Signal"
        draft_id, edit_url = ng.create_hubspot_draft(hubspot_token, subject, subject, html)
        return _cors(jsonify({"draft_id": draft_id, "edit_url": edit_url}))
    except Exception as e:
        return _cors(jsonify({"error": str(e)}), 500)


def _cors(response, status=200):
    response.headers["Access-Control-Allow-Origin"]  = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.status_code = status
    return response
