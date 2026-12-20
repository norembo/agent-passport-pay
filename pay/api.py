"""Minimal Pay API (stdlib only): escrow lifecycle over HTTP.
Endpoints:
  POST /escrow            {task_id, buyer, worker, amount, min_trust_score}
  POST /escrow/{id}/verify {verifier, outcome, human_approved}
  GET  /escrow/{id}
  GET  /credit/{agent_id}?score=&verified_tasks=
No real money moves; this is the MVP surface for integration tests."""
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
sys.path.insert(0, os.path.dirname(__file__))
from escrow import Escrow, credit_limit

STORE = {}

class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/escrow":
            e = Escrow(data["task_id"], data["buyer"], data["worker"], float(data["amount"]),
                       min_trust_score=float(data.get("min_trust_score", 50)))
            STORE[e.task_id] = e
            return self._json(201, {"task_id": e.task_id, "status": e.status})
        if self.path.startswith("/escrow/") and self.path.endswith("/verify"):
            task_id = self.path.split("/")[2]
            e = STORE.get(task_id)
            if not e: return self._json(404, {"error": "escrow_not_found"})
            try:
                status = e.verify_and_release(data["verifier"], data["outcome"],
                                              bool(data.get("human_approved", False)))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"task_id": task_id, "status": status})
        return self._json(404, {"error": "not_found"})
    def do_GET(self):
        u = urlparse(self.path)
        if u.path.startswith("/escrow/"):
            e = STORE.get(u.path.split("/")[2])
            if not e: return self._json(404, {"error": "escrow_not_found"})
            return self._json(200, {"task_id": e.task_id, "buyer": e.buyer, "worker": e.worker,
                                    "amount": e.amount, "status": e.status, "history": e.history})
        if u.path.startswith("/credit/"):
            q = parse_qs(u.query)
            score = float(q.get("score", [50])[0]); verified = int(q.get("verified_tasks", [0])[0])
            return self._json(200, {"agent_id": u.path.split("/")[2],
                                    "credit_limit": credit_limit(score, verified)})
        return self._json(404, {"error": "not_found"})
    def log_message(self, *a): pass

if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8791), Handler).serve_forever()
