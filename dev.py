"""
Local dev server — serves the frontend + all API routes on http://localhost:5050
Usage: python3 dev.py
"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "automation"))

from flask import Flask, request, jsonify, send_file

app = Flask(__name__)

@app.route("/")
def index():
    return send_file(os.path.join(os.path.dirname(__file__), "public", "index.html"))

@app.route("/api/generate", methods=["POST", "OPTIONS"])
def generate():
    if request.method == "OPTIONS":
        return _cors(jsonify({}))
    try:
        from api.generate import run
        result = run(request.get_json(force=True) or {})
        return _cors(jsonify(result))
    except Exception as e:
        return _cors(jsonify({"error": str(e)}), 500)

@app.route("/api/push", methods=["POST", "OPTIONS"])
def push():
    if request.method == "OPTIONS":
        return _cors(jsonify({}))
    try:
        from api.push import run
        result = run(request.get_json(force=True) or {})
        return _cors(jsonify(result))
    except PermissionError as e:
        return _cors(jsonify({"error": str(e)}), 403)
    except Exception as e:
        return _cors(jsonify({"error": str(e)}), 500)

def _cors(response, status=200):
    response.headers["Access-Control-Allow-Origin"]  = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.status_code = status
    return response

if __name__ == "__main__":
    print("\n  Allium Signal — dev server")
    print("  → http://localhost:5050\n")
    app.run(host="0.0.0.0", port=5050, debug=True)
