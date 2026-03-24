from http.server import BaseHTTPRequestHandler
import sys, os, json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "automation"))
import newsletter_generator as ng


def run(body):
    expected_pin  = os.environ.get("HUBSPOT_PUSH_PIN", "")
    submitted_pin = body.get("pin", "")
    if not expected_pin or submitted_pin != expected_pin:
        raise PermissionError("Invalid PIN")

    hubspot_token = os.environ.get("HUBSPOT_API_TOKEN", "")
    if not hubspot_token:
        raise ValueError("HUBSPOT_API_TOKEN not configured")

    html     = body.get("html", "")
    date_str = body.get("date_str", "")
    subject  = f"The Allium Signal — {date_str}" if date_str else "The Allium Signal"

    if not html:
        raise ValueError("html is required")

    draft_id, edit_url = ng.create_hubspot_draft(hubspot_token, subject, subject, html)
    return {"draft_id": draft_id, "edit_url": edit_url}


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
        except PermissionError as e:
            self._respond(403, {"error": str(e)})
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
        pass
